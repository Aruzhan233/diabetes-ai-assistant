import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../core/api_client.dart';
import '../core/local_store.dart';
import '../domain/models.dart';

enum SessionStatus { loading, signedOut, signedIn }

/// Account, profile and interface language.
///
/// The session is cached on the phone, so the app opens without internet. An
/// expired token does not lock the user out: [needsSignIn] only pauses the
/// requests, while adding readings and the emergency screen keep working.
class SessionController extends ChangeNotifier {
  SessionController({required this.api, required this.store}) {
    api.onUnauthorized = _onUnauthorized;
  }

  static const _sessionKey = 'session';
  static const _languageKey = 'language';
  static const _introKey = 'intro_seen';
  static const languages = ['ru', 'kk', 'en'];

  final ApiClient api;
  final LocalStore store;

  SessionStatus status = SessionStatus.loading;
  AppUser? user;
  PatientProfile? profile;
  bool needsSignIn = false;
  String language = 'ru';
  bool introSeen = false;

  /// Phone number of a parent or a close person for the emergency screen. It is
  /// kept only on this phone, because the backend has no field for it.
  String? emergencyPhone;

  /// Profile whose readings may be sent and loaded now, or null.
  String? get syncProfileId => needsSignIn ? null : profile?.id;

  Future<void> restore({String? deviceLanguage}) async {
    try {
      final saved = await store.read(_languageKey) ?? deviceLanguage;
      if (languages.contains(saved)) language = saved!;
      introSeen = await store.read(_introKey) != null;

      final raw = await store.read(_sessionKey);
      if (raw != null) {
        final json = jsonDecode(raw) as Map<String, dynamic>;
        user = AppUser.fromJson(json['user'] as Map<String, dynamic>);
        final cached = json['profile'] as Map<String, dynamic>?;
        profile = cached == null ? null : PatientProfile(cached);
        api.token = json['token'] as String?;
        emergencyPhone = await store.read(_phoneKey(user!));
      }
    } catch (error) {
      // Unreadable storage (for example a lost key): the user signs in again.
      debugPrint('Session could not be restored: ${error.runtimeType}');
      user = null;
      profile = null;
      api.token = null;
    }
    status = user == null ? SessionStatus.signedOut : SessionStatus.signedIn;
    notifyListeners();
  }

  Future<void> signIn(String email, String password) async {
    final result = await api.login(email, password);
    final sameUser = result.user.id == user?.id;
    api.token = result.token;
    user = result.user;
    if (!sameUser) {
      profile = null;
      emergencyPhone = null;
    }
    needsSignIn = false;
    status = SessionStatus.signedIn;
    try {
      emergencyPhone = await store.read(_phoneKey(result.user));
      if (result.user.isPatient) profile = await api.getProfile();
    } on Exception {
      // Signed in, but the profile did not load: the app offers a retry.
    }
    await _persist();
    notifyListeners();
  }

  Future<void> register(String email, String password, String role) =>
      api.register(
        email: email,
        password: password,
        role: role,
        language: language,
      );

  /// Loads the profile again. Without internet the cached one stays.
  Future<void> refreshProfile() async {
    final owner = user;
    if (owner == null || !owner.isPatient || needsSignIn) return;
    final fresh = await api.getProfile();
    await _setProfile(owner, fresh);
  }

  Future<void> updateProfile(Map<String, dynamic> changes) async {
    final owner = user;
    if (owner == null) return;
    final fresh = await api.updateProfile(changes);
    await _setProfile(owner, fresh);
  }

  Future<void> setLanguage(String value) async {
    if (value == language) return;
    language = value;
    notifyListeners();
    await store.write(_languageKey, value);
    if (profile != null && !needsSignIn) {
      try {
        await updateProfile({'language': value});
      } on Exception {
        // The interface language already changed; the server copy can wait.
      }
    }
  }

  static String _phoneKey(AppUser user) => 'emergency_phone_${user.id}';

  Future<void> setEmergencyPhone(String? value) async {
    final owner = user;
    if (owner == null) return;
    final key = _phoneKey(owner);
    await (value == null ? store.delete(key) : store.write(key, value));
    emergencyPhone = value;
    notifyListeners();
  }

  Future<void> finishIntro() async {
    introSeen = true;
    notifyListeners();
    await store.write(_introKey, '1');
  }

  Future<void> signOut() async {
    user = null;
    profile = null;
    emergencyPhone = null;
    needsSignIn = false;
    api.token = null;
    status = SessionStatus.signedOut;
    notifyListeners();
    await store.delete(_sessionKey);
  }

  Future<void> _setProfile(AppUser owner, PatientProfile value) async {
    // The account may have changed while the request was running.
    if (user?.id != owner.id) return;
    profile = value;
    notifyListeners();
    await _persist();
  }

  void _onUnauthorized() {
    if (status != SessionStatus.signedIn || needsSignIn) return;
    needsSignIn = true;
    notifyListeners();
  }

  Future<void> _persist() => store.write(
    _sessionKey,
    jsonEncode({
      'token': api.token,
      'user': user?.toJson(),
      'profile': profile?.json,
    }),
  );
}
