import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../core/api_client.dart';
import '../core/local_store.dart';
import '../domain/models.dart';

/// Glucose readings on the phone and the offline queue (FR-07).
///
/// A reading is first saved on the device and then sent. It stays in the queue
/// until the server confirms it, and is always sent with the same client_uuid.
/// After sending, the newest readings are loaded from the server, so entries
/// made on another phone or by a parent appear here too.
class ReadingsController extends ChangeNotifier {
  ReadingsController({
    required this.api,
    required this.store,
    required this.syncProfileId,
  });

  final ApiClient api;
  final LocalStore store;

  /// Profile id for requests, or null while the user has to sign in again.
  final String? Function() syncProfileId;

  String? _userId;
  List<GlucoseReading> _items = const [];
  Future<void> _ready = Future.value();
  bool _loadFailed = false;
  bool _syncing = false;
  bool _syncAgain = false;

  /// Newest first.
  List<GlucoseReading> get items => _items;
  GlucoseReading? get latest => _items.isEmpty ? null : _items.first;
  int get pendingCount => _items.where((r) => !r.synced).length;

  static String _key(String userId) => 'readings_$userId';

  /// Switches to the readings of [userId]. Each account has its own list, so
  /// one user's data is never shown to, or sent as, another user.
  Future<void> bind(String? userId) {
    if (userId == _userId) return _ready;
    _userId = userId;
    _items = const [];
    notifyListeners();
    return _ready = _load();
  }

  Future<void> add(GlucoseReading reading) async {
    final owner = _userId;
    await _ready;
    if (_loadFailed) await (_ready = _load());
    if (owner == null || owner != _userId || _loadFailed) {
      throw StateError('Readings storage is not available');
    }
    _items = [reading, ..._items]
      ..sort((a, b) => b.measuredAt.compareTo(a.measuredAt));
    notifyListeners();
    await _persist(owner);
    unawaited(sync());
  }

  /// Sends the queue, oldest reading first, and loads the server's readings.
  /// Safe to call at any time.
  Future<void> sync() async {
    if (_syncing) {
      // For example, a reading was added while the queue is being sent.
      _syncAgain = true;
      return;
    }
    _syncing = true;
    try {
      do {
        _syncAgain = false;
        await _syncOnce();
      } while (_syncAgain);
    } finally {
      _syncing = false;
    }
  }

  Future<void> _syncOnce() async {
    final owner = _userId;
    await _ready;
    if (owner == null || owner != _userId || _loadFailed) return;
    final queue = _items.where((r) => !r.synced).toList().reversed;
    for (final reading in queue) {
      final profileId = syncProfileId();
      if (owner != _userId || profileId == null) return;
      if (!await _trySend(profileId, reading)) return;
    }
    final profileId = syncProfileId();
    if (owner != _userId || profileId == null) return;
    await _pull(owner, profileId);
  }

  /// Replaces the sent readings with the server's list, so that edits and
  /// deletions made elsewhere are applied. Unsent readings are never touched.
  Future<void> _pull(String owner, String profileId) async {
    final List<GlucoseReading> fromServer;
    try {
      fromServer = await api.getReadings(profileId);
    } on Exception {
      return;
    }
    if (owner != _userId) return;
    final known = {for (final r in fromServer) r.clientUuid};
    _items = [
      ...fromServer,
      ..._items.where((r) => !r.synced && !known.contains(r.clientUuid)),
    ]..sort((a, b) => b.measuredAt.compareTo(a.measuredAt));
    notifyListeners();
    await _persist(owner);
  }

  /// Returns false when the rest of the queue should wait.
  Future<bool> _trySend(String profileId, GlucoseReading reading) async {
    final owner = _userId!;
    try {
      await api.sendReading(profileId, reading);
    } on NetworkException {
      return false;
    } on ApiException catch (error) {
      // 409: the server already has this client_uuid.
      if (error.status != 409) {
        // A rejected reading stays in the queue but does not block the others.
        return error.status == 400 || error.status == 422;
      }
    }
    if (owner != _userId) return false;
    _items = [
      for (final item in _items)
        item.clientUuid == reading.clientUuid ? item.markSynced() : item,
    ];
    notifyListeners();
    await _persist(owner);
    return true;
  }

  /// Deletes a reading that is already on the server (needs the internet).
  Future<void> remove(GlucoseReading reading) async {
    final owner = _userId;
    final serverId = reading.serverId;
    final profileId = syncProfileId();
    if (owner == null || profileId == null) throw const ApiException(401);
    if (serverId == null) return;
    await api.deleteReading(profileId, serverId);
    if (owner != _userId) return;
    _items = [
      for (final item in _items)
        if (item.clientUuid != reading.clientUuid) item,
    ];
    notifyListeners();
    await _persist(owner);
  }

  /// Removes the current user's readings from the phone.
  Future<void> clearLocal() async {
    final owner = _userId;
    if (owner == null) return;
    _items = const [];
    notifyListeners();
    await store.delete(_key(owner));
  }

  Future<void> _load() async {
    final owner = _userId;
    _loadFailed = false;
    if (owner == null) return;
    try {
      final raw = await store.read(_key(owner));
      if (raw == null || owner != _userId) return;
      _items = [
        for (final json in jsonDecode(raw) as List)
          GlucoseReading.fromJson(json as Map<String, dynamic>),
      ];
      notifyListeners();
    } catch (error) {
      // Do not continue with an empty list: saving it would erase the history.
      debugPrint('Readings could not be loaded: ${error.runtimeType}');
      if (owner == _userId) _loadFailed = true;
    }
  }

  Future<void> _persist(String owner) => store.write(
    _key(owner),
    jsonEncode([for (final r in _items) r.toJson()]),
  );
}
