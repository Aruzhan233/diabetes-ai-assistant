import 'dart:convert';

import 'package:diados/core/api_client.dart';
import 'package:diados/domain/models.dart';
import 'package:diados/state/readings_controller.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'fakes.dart';

void main() {
  late MemoryStore store;
  late List<String> sent;
  late List<Map<String, dynamic>> server;
  late bool online;
  late Future<http.Response> Function() answer;

  ReadingsController controller() => ReadingsController(
    api: ApiClient(
      baseUrl: 'http://test',
      client: MockClient((request) async {
        expect(request.url.path, '/api/v1/patients/p1/readings');
        if (request.method == 'GET') {
          return online
              ? http.Response(jsonEncode(server), 200)
              : throw http.ClientException('off');
        }
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        sent.add(body['client_uuid'] as String);
        final response = await answer();
        if (response.statusCode == 201) {
          server.add({
            'client_uuid': body['client_uuid'],
            'value_mmol': '${body['value']}',
            'tag': body['tag'],
            'measured_at': body['measured_at'],
          });
        }
        return response;
      }),
    ),
    store: store,
    syncProfileId: () => 'p1',
  );

  GlucoseReading reading(double mmol, int hour) => GlucoseReading.create(
    mmol: mmol,
    measuredAt: DateTime.now().subtract(Duration(hours: 24 - hour)),
  );

  Future<http.Response> offline() async => throw http.ClientException('off');
  Future<http.Response> status(int code) async => http.Response('{}', code);

  setUp(() {
    store = MemoryStore();
    sent = [];
    server = [];
    online = false;
    answer = offline;
  });

  test('keeps readings offline and sends them once, oldest first', () async {
    final first = reading(6.4, 1);
    final second = reading(7.1, 2);
    final before = controller();
    await before.bind('u1');
    await before.add(first);
    await before.add(second);
    await pumpEventQueue();
    expect(before.pendingCount, 2);

    // The app restarts and the network is back.
    final after = controller();
    await after.bind('u1');
    expect(after.pendingCount, 2);
    sent.clear();
    online = true;
    answer = () => status(201);
    await after.sync();
    expect(sent, [first.clientUuid, second.clientUuid]);
    expect(after.pendingCount, 0);

    await after.sync();
    expect(sent, hasLength(2));
  });

  test('409 means that the server already has the reading', () async {
    answer = () => status(409);
    final readings = controller();
    await readings.bind('u1');
    await readings.add(reading(6.4, 1));
    await pumpEventQueue();
    expect(readings.pendingCount, 0);
  });

  test('nothing is lost while the endpoint does not exist', () async {
    answer = () => status(404);
    final readings = controller();
    await readings.bind('u1');
    await readings.add(reading(6.4, 1));
    await pumpEventQueue();
    expect(readings.pendingCount, 1);
  });

  test('loads server readings and keeps the unsent ones', () async {
    final readings = controller();
    await readings.bind('u1');
    await readings.add(reading(6.4, 1));
    await pumpEventQueue();

    // The server refuses the queued reading, but has one from a parent.
    online = true;
    answer = () => status(422);
    server.add({
      'client_uuid': 'from-parent',
      'value_mmol': '8.80',
      'tag': 'bedtime',
      'measured_at': DateTime.now().toUtc().toIso8601String(),
    });
    await readings.sync();
    expect(readings.items, hasLength(2));
    expect(readings.latest!.mmol, 8.8);
    expect(readings.pendingCount, 1);

    // The entry was deleted elsewhere.
    server.clear();
    await readings.sync();
    expect(readings.items.single.synced, isFalse);
  });

  test('another account does not see the readings', () async {
    final readings = controller();
    await readings.bind('u1');
    await readings.add(reading(6.4, 1));
    await readings.bind('u2');
    expect(readings.items, isEmpty);
    await readings.bind('u1');
    expect(readings.items, hasLength(1));
  });

  test('unreadable storage is not overwritten with an empty list', () async {
    final saved = controller();
    await saved.bind('u1');
    await saved.add(reading(6.4, 1));
    await pumpEventQueue();

    store.failReads = true;
    final readings = controller();
    await readings.bind('u1');
    await expectLater(readings.add(reading(7, 2)), throwsStateError);

    store.failReads = false;
    await readings.add(reading(7, 2));
    expect(readings.items, hasLength(2));
  });
}
