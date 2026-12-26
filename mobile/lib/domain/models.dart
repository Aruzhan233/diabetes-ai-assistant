import 'dart:math';

import 'glucose.dart';

class AppUser {
  const AppUser({required this.id, required this.email, required this.role});

  final String id;
  final String email;

  /// patient, parent, doctor or admin.
  final String role;

  bool get isPatient => role == 'patient';

  factory AppUser.fromJson(Map<String, dynamic> json) => AppUser(
    id: json['id'] as String,
    email: json['email'] as String,
    role: json['role'] as String,
  );

  Map<String, dynamic> toJson() => {'id': id, 'email': email, 'role': role};
}

/// The patient profile as the API returns it. The raw JSON is kept so that the
/// profile can be cached for offline use without losing fields.
class PatientProfile {
  const PatientProfile(this.json);

  final Map<String, dynamic> json;

  /// Used in /patients/{id}/... addresses. It differs from the user id.
  String? get id => json['id'] as String?;
  String? get diabetesType => json['diabetes_type'] as String?;
  String? get treatmentType => json['treatment_type'] as String?;
  GlucoseUnit get unit => GlucoseUnit.fromApi(json['units']);
  Thresholds get thresholds =>
      Thresholds.fromJson(json['thresholds'] as Map<String, dynamic>?);

  /// Start and end as "HH:mm", or null when quiet hours are off.
  ({String start, String end})? get quietHours {
    final raw = json['quiet_hours'] as Map<String, dynamic>?;
    final start = raw?['start'];
    final end = raw?['end'];
    if (start is! String || end is! String) return null;
    return (start: start, end: end);
  }

  bool get isOnboarded => diabetesType != null && treatmentType != null;
}

/// When the reading was taken (FR-02). [apiValue] is sent to the backend.
enum ReadingTag {
  fasting('fasting'),
  beforeMeal('before_meal'),
  afterMeal('after_meal'),
  bedtime('bedtime'),
  night('night');

  const ReadingTag(this.apiValue);

  final String apiValue;

  static ReadingTag? fromApi(Object? value) {
    for (final tag in values) {
      if (tag.apiValue == value) return tag;
    }
    return null;
  }
}

/// What may have affected the reading (FR-19).
enum ReadingContext { stress, sport, sleep }

class GlucoseReading {
  const GlucoseReading({
    required this.clientUuid,
    required this.mmol,
    required this.measuredAt,
    this.tag,
    this.context = const {},
    this.serverId,
    this.synced = false,
  });

  factory GlucoseReading.create({
    required double mmol,
    required DateTime measuredAt,
    ReadingTag? tag,
    Set<ReadingContext> context = const {},
  }) => GlucoseReading(
    clientUuid: newUuid(),
    mmol: (mmol * 100).round() / 100,
    measuredAt: measuredAt,
    tag: tag,
    context: context,
  );

  /// Created once on the phone. The server uses it to ignore repeated sends.
  final String clientUuid;
  final double mmol;
  final DateTime measuredAt;
  final ReadingTag? tag;
  final Set<ReadingContext> context;

  /// Known after the reading has been loaded from the server.
  final String? serverId;
  final bool synced;

  GlucoseReading markSynced() => GlucoseReading(
    clientUuid: clientUuid,
    mmol: mmol,
    measuredAt: measuredAt,
    tag: tag,
    context: context,
    serverId: serverId,
    synced: true,
  );

  /// A reading from the server. Decimals come as text ("6.40").
  factory GlucoseReading.fromApi(Map<String, dynamic> json) => GlucoseReading(
    clientUuid: json['client_uuid'] as String,
    mmol: double.parse('${json['value_mmol']}'),
    measuredAt: DateTime.parse(json['measured_at'] as String).toLocal(),
    tag: ReadingTag.fromApi(json['tag']),
    context: _contextFrom(json['context']),
    serverId: json['id'] as String?,
    synced: true,
  );

  /// A reading from the phone storage.
  factory GlucoseReading.fromJson(Map<String, dynamic> json) => GlucoseReading(
    clientUuid: json['client_uuid'] as String,
    mmol: (json['mmol'] as num).toDouble(),
    measuredAt: DateTime.parse(json['measured_at'] as String).toLocal(),
    tag: ReadingTag.fromApi(json['tag']),
    context: _contextFrom(json['context']),
    serverId: json['server_id'] as String?,
    synced: json['synced'] == true,
  );

  static Set<ReadingContext> _contextFrom(Object? json) => {
    for (final item in ReadingContext.values)
      if (json is Map && json[item.name] == true) item,
  };

  /// The API format: only the selected flags, or null.
  Map<String, bool>? get contextJson =>
      context.isEmpty ? null : {for (final item in context) item.name: true};

  Map<String, dynamic> toJson() => {
    'client_uuid': clientUuid,
    'mmol': mmol,
    'measured_at': measuredAt.toUtc().toIso8601String(),
    'tag': tag?.apiValue,
    'context': contextJson,
    'server_id': serverId,
    'synced': synced,
  };
}

/// Random UUID (version 4).
String newUuid() {
  final random = Random.secure();
  final bytes = List<int>.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
      '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
}
