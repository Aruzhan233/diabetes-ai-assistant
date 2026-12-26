import 'package:diados/core/local_store.dart';

class MemoryStore implements LocalStore {
  final Map<String, String> data = {};
  bool failReads = false;

  @override
  Future<String?> read(String key) async {
    if (failReads) throw Exception('storage is locked');
    return data[key];
  }

  @override
  Future<void> write(String key, String value) async => data[key] = value;

  @override
  Future<void> delete(String key) async => data.remove(key);
}
