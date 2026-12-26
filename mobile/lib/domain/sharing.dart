/// Access of a parent or a doctor to the patient's data (FR-08, FR-09).
class CareLink {
  const CareLink({
    required this.id,
    required this.memberId,
    required this.role,
    required this.fullAccess,
    required this.active,
    required this.createdAt,
  });

  final String id;
  final String memberId;

  /// parent or doctor.
  final String role;

  /// False: the member sees alerts only.
  final bool fullAccess;
  final bool active;
  final DateTime createdAt;

  bool get isParent => role == 'parent';

  factory CareLink.fromApi(Map<String, dynamic> json) => CareLink(
    id: json['id'] as String,
    memberId: json['member_id'] as String,
    role: json['role'] as String,
    fullAccess: json['visibility'] == 'full',
    active: json['status'] == 'active',
    createdAt: DateTime.parse(json['created_at'] as String).toLocal(),
  );
}

/// One line of the access history (NFR-05).
class AccessEvent {
  const AccessEvent({
    required this.actorId,
    required this.action,
    required this.at,
  });

  final String? actorId;
  final String action;
  final DateTime at;

  factory AccessEvent.fromApi(Map<String, dynamic> json) => AccessEvent(
    actorId: json['actor_id'] as String?,
    action: json['action'] as String,
    at: DateTime.parse(json['at'] as String).toLocal(),
  );
}
