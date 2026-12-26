import 'dart:convert';

import 'package:diados/core/api_client.dart';
import 'package:diados/state/session_controller.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'fakes.dart';

void main() {
  const profile = {
    'id': 'p1',
    'diabetes_type': '1',
    'treatment_type': 'insulin',
    'units': 'mmol/L',
    'language': 'ru',
  };

  test('sign in is remembered and works offline after a restart', () async {
    final store = MemoryStore();
    final session = SessionController(
      store: store,
      api: ApiClient(
        baseUrl: 'http://test',
        client: MockClient((request) async {
          if (request.url.path == '/api/v1/auth/login') {
            return http.Response(
              jsonEncode({
                'access_token': 'abc',
                'user': {'id': 'u1', 'email': 'a@b.kz', 'role': 'patient'},
              }),
              200,
            );
          }
          expect(request.headers['Authorization'], 'Bearer abc');
          return http.Response(jsonEncode(profile), 200);
        }),
      ),
    );
    await session.restore();
    expect(session.status, SessionStatus.signedOut);
    await session.signIn('a@b.kz', 'password1');
    expect(session.profile!.isOnboarded, isTrue);

    final restarted = SessionController(
      store: store,
      api: ApiClient(
        baseUrl: 'http://test',
        client: MockClient((_) async => throw http.ClientException('off')),
      ),
    );
    await restarted.restore();
    expect(restarted.status, SessionStatus.signedIn);
    expect(restarted.profile!.diabetesType, '1');
  });

  test('an expired token pauses sync but keeps the user in the app', () async {
    final store = MemoryStore();
    store.data['session'] = jsonEncode({
      'token': 'old',
      'user': {'id': 'u1', 'email': 'a@b.kz', 'role': 'patient'},
      'profile': profile,
    });
    final session = SessionController(
      store: store,
      api: ApiClient(
        baseUrl: 'http://test',
        client: MockClient((_) async => http.Response('{}', 401)),
      ),
    );
    await session.restore();
    await expectLater(session.refreshProfile(), throwsA(isA<ApiException>()));
    expect(session.needsSignIn, isTrue);
    expect(session.syncProfileId, isNull);
    expect(session.status, SessionStatus.signedIn);
    expect(session.profile, isNotNull);
  });
}
