import 'package:flutter/foundation.dart';

import '../core/api_client.dart';
import '../domain/health_log.dart';

/// Meals, insulin, activity, symptoms and medication.
///
/// Unlike glucose readings, these entries need the internet: the API has no
/// client_uuid for them, so a repeated send could create a duplicate dose.
class LogController extends ChangeNotifier {
  LogController({required this.api, required this.syncProfileId});

  final ApiClient api;

  /// Profile id for requests, or null while the user has to sign in again.
  final String? Function() syncProfileId;

  String? _profileId;
  List<LogEntry> _entries = const [];

  /// Newest first.
  List<LogEntry> get entries => _entries;
  bool loading = false;
  Object? error;

  /// Switches to another profile and loads its entries.
  Future<void> bind(String? profileId) async {
    if (profileId == _profileId) return;
    _profileId = profileId;
    _entries = const [];
    error = null;
    notifyListeners();
    await refresh();
  }

  Future<void> refresh() async {
    final profileId = _profileId;
    if (profileId == null) return;
    loading = true;
    notifyListeners();
    List<LogEntry>? fresh;
    Object? failure;
    try {
      fresh = await api.getLogEntries(_requireAccess());
    } on Exception catch (e) {
      failure = e;
    }
    if (profileId != _profileId) return;
    if (fresh != null) _entries = fresh;
    error = failure;
    loading = false;
    notifyListeners();
  }

  Future<void> add(
    LogKind kind,
    DateTime at,
    Map<String, dynamic> details,
  ) async {
    await api.addLogEntry(_requireAccess(), kind, at, details);
    await refresh();
  }

  Future<void> remove(LogEntry entry) async {
    await api.deleteLogEntry(_requireAccess(), entry.id);
    await refresh();
  }

  String _requireAccess() => syncProfileId() ?? (throw const ApiException(401));
}
