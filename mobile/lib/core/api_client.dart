import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../domain/glucose.dart';
import '../domain/health_log.dart';
import '../domain/models.dart';
import '../domain/sharing.dart';

/// The server answered with an error status.
class ApiException implements Exception {
  const ApiException(this.status);

  final int status;

  @override
  String toString() => 'ApiException($status)';
}

/// The server could not be reached.
class NetworkException implements Exception {
  const NetworkException();
}

/// A one-time invitation. The code is shown only once.
typedef Invite = ({String code, DateTime expiresAt});

typedef LoginResult = ({String token, AppUser user});

/// All requests to the FastAPI backend.
class ApiClient {
  ApiClient({required String baseUrl, http.Client? client})
    : _baseUrl = baseUrl,
      _client = client ?? http.Client();

  final String _baseUrl;
  final http.Client _client;

  String? token;

  /// Called when the server rejects the current token (it lives 30 minutes).
  void Function()? onUnauthorized;

  Future<LoginResult> login(String email, String password) async {
    final body = await _json(
      'POST',
      '/auth/login',
      body: {'email': email, 'password': password},
      authorized: false,
    );
    return (
      token: body['access_token'] as String,
      user: AppUser.fromJson(body['user'] as Map<String, dynamic>),
    );
  }

  Future<void> register({
    required String email,
    required String password,
    required String role,
    required String language,
  }) => _send(
    'POST',
    '/auth/register',
    body: {
      'email': email,
      'password': password,
      'role': role,
      'language': language,
    },
    authorized: false,
  );

  Future<PatientProfile> getProfile() async =>
      PatientProfile(await _json('GET', '/users/me/profile'));

  Future<PatientProfile> updateProfile(Map<String, dynamic> changes) async =>
      PatientProfile(await _json('PATCH', '/users/me/profile', body: changes));

  Future<Uint8List> exportData() async =>
      (await _send('GET', '/users/me/export')).bodyBytes;

  Future<void> deleteAccount(String password) =>
      _send('DELETE', '/users/me', body: {'password': password});

  /// Sends one reading (DIP-25). [profileId] is the PatientProfile id, not the
  /// user id. The same client_uuid can be sent again without a duplicate.
  Future<void> sendReading(String profileId, GlucoseReading reading) => _send(
    'POST',
    '/patients/$profileId/readings',
    body: {
      'client_uuid': reading.clientUuid,
      'value': reading.mmol,
      'unit': GlucoseUnit.mmol.apiValue,
      'tag': reading.tag?.apiValue,
      'context': reading.contextJson,
      'measured_at': reading.measuredAt.toUtc().toIso8601String(),
    },
  );

  /// The newest readings of the profile, at most 200 (the API limit).
  Future<List<GlucoseReading>> getReadings(String profileId) async => [
    for (final json in await _list('/patients/$profileId/readings?limit=200'))
      GlucoseReading.fromApi(json),
  ];

  Future<void> deleteReading(String profileId, String readingId) =>
      _send('DELETE', '/patients/$profileId/readings/$readingId');

  /// The newest 200 diary entries.
  Future<List<LogEntry>> getLogEntries(String profileId) async => [
    for (final json in await _list(
      '/patients/$profileId/log-entries?limit=200',
    ))
      ?LogEntry.fromApi(json),
  ];

  Future<void> addLogEntry(
    String profileId,
    LogKind kind,
    DateTime at,
    Map<String, dynamic> details,
  ) => _send(
    'POST',
    '/patients/$profileId/log-entries',
    body: {
      'kind': kind.name,
      'at': at.toUtc().toIso8601String(),
      'details': details,
    },
  );

  Future<void> deleteLogEntry(String profileId, String entryId) =>
      _send('DELETE', '/patients/$profileId/log-entries/$entryId');

  Future<List<CareLink>> getLinks() async => [
    for (final json in await _list('/links')) CareLink.fromApi(json),
  ];

  /// [role] is parent or doctor. The code is valid for 24 hours.
  Future<Invite> createInvite(String role) async {
    final body = await _json('POST', '/invites', body: {'for_role': role});
    return (
      code: body['code'] as String,
      expiresAt: DateTime.parse(body['expires_at'] as String).toLocal(),
    );
  }

  Future<void> setLinkAccess(String linkId, {required bool full}) => _send(
    'PATCH',
    '/links/$linkId',
    body: {'visibility': full ? 'full' : 'alerts_only'},
  );

  Future<void> revokeLink(String linkId) => _send('DELETE', '/links/$linkId');

  Future<List<AccessEvent>> getAccessHistory() async => [
    for (final json in await _list('/me/access-history'))
      AccessEvent.fromApi(json),
  ];

  Future<List<Map<String, dynamic>>> _list(String path) async {
    final response = await _send('GET', path);
    final items = jsonDecode(utf8.decode(response.bodyBytes)) as List;
    return items.cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> _json(
    String method,
    String path, {
    Map<String, dynamic>? body,
    bool authorized = true,
  }) async {
    final response = await _send(
      method,
      path,
      body: body,
      authorized: authorized,
    );
    return jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>;
  }

  Future<http.Response> _send(
    String method,
    String path, {
    Map<String, dynamic>? body,
    bool authorized = true,
  }) async {
    final sentToken = authorized ? token : null;
    final request = http.Request(method, Uri.parse('$_baseUrl/api/v1$path'));
    if (sentToken != null) {
      request.headers['Authorization'] = 'Bearer $sentToken';
    }
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }

    final http.Response response;
    try {
      response = await _client
          .send(request)
          .then(http.Response.fromStream)
          .timeout(const Duration(seconds: 15));
    } on Exception {
      // No connection, timeout or TLS failure: the caller may retry later.
      throw const NetworkException();
    }

    if (response.statusCode >= 200 && response.statusCode < 300) {
      return response;
    }
    // Ignore a late 401 for a token that has already been replaced.
    if (response.statusCode == 401 && authorized && sentToken == token) {
      onUnauthorized?.call();
    }
    throw ApiException(response.statusCode);
  }
}
