import 'dart:convert';

import 'package:diados/core/api_client.dart';
import 'package:diados/domain/health_log.dart';
import 'package:diados/domain/models.dart';
import 'package:diados/state/log_controller.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// Checks the request format against the DIP-24 and DIP-25 API.
void main() {
  test('a meal is sent in the API format and the list is reloaded', () async {
    final requests = <http.Request>[];
    final logs = LogController(
      syncProfileId: () => 'p1',
      api: ApiClient(
        baseUrl: 'http://test',
        client: MockClient((request) async {
          requests.add(request);
          if (request.method == 'POST') return http.Response('{}', 201);
          return http.Response(
            jsonEncode([
              {
                'id': 'e1',
                'kind': 'meal',
                'at': '2026-12-26T05:00:00Z',
                'details': {'description': 'rice', 'carbs_g': 45.0},
              },
              {'id': 'e2', 'kind': 'future_kind', 'at': '2026-12-26T05:00:00Z'},
            ]),
            200,
          );
        }),
      ),
    );
    await logs.bind('p1');
    requests.clear();
    await logs.add(LogKind.meal, DateTime.utc(2026, 12, 26, 5), {
      'description': 'rice',
      'carbs_g': 45.0,
    });
    expect(requests.first.url.path, '/api/v1/patients/p1/log-entries');
    expect(jsonDecode(requests.first.body), {
      'kind': 'meal',
      'at': '2026-12-26T05:00:00.000Z',
      'details': {'description': 'rice', 'carbs_g': 45.0},
    });
    // An unknown kind is skipped instead of breaking the diary.
    expect(logs.entries.single.kind, LogKind.meal);
  });

  test('context tags are sent only when selected', () async {
    final bodies = <Map<String, dynamic>>[];
    final api = ApiClient(
      baseUrl: 'http://test',
      client: MockClient((request) async {
        bodies.add(jsonDecode(request.body) as Map<String, dynamic>);
        return http.Response('{}', 201);
      }),
    );
    GlucoseReading reading(Set<ReadingContext> context) =>
        GlucoseReading.create(
          mmol: 6.4,
          measuredAt: DateTime.utc(2026, 12, 26),
          context: context,
        );
    await api.sendReading('p1', reading({ReadingContext.sport}));
    await api.sendReading('p1', reading({}));
    expect(bodies[0]['context'], {'sport': true});
    expect(bodies[1]['context'], isNull);
  });
}
