import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Key-value storage on the device. Tests replace it with an in-memory one.
abstract class LocalStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

/// Encrypted storage (Keychain on iOS, Keystore on Android). The access token
/// and the glucose readings are both kept here, never in plain preferences.
class SecureLocalStore implements LocalStore {
  SecureLocalStore([this._storage = const FlutterSecureStorage()]);

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}
