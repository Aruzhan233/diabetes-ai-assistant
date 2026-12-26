/// Diary entries other than glucose (FR-03). The names match the DIP-25 API.
enum LogKind {
  meal,
  insulin,
  activity,
  symptom,
  medication;

  static LogKind? fromApi(Object? value) => values.asNameMap()[value];
}

class LogEntry {
  const LogEntry({
    required this.id,
    required this.kind,
    required this.at,
    required this.details,
  });

  final String id;
  final LogKind kind;
  final DateTime at;
  final Map<String, dynamic> details;

  /// Returns null for a kind that this version of the app does not know.
  static LogEntry? fromApi(Map<String, dynamic> json) {
    final kind = LogKind.fromApi(json['kind']);
    if (kind == null) return null;
    return LogEntry(
      id: json['id'] as String,
      kind: kind,
      at: DateTime.parse(json['at'] as String).toLocal(),
      details: json['details'] as Map<String, dynamic>? ?? const {},
    );
  }
}
