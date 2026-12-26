import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../domain/sharing.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';

/// Who can see the data: invitations, access and its history (FR-08, FR-09).
class SharingScreen extends StatefulWidget {
  const SharingScreen({super.key});

  @override
  State<SharingScreen> createState() => _SharingScreenState();
}

class _SharingScreenState extends State<SharingScreen> {
  ApiClient? _api;
  List<CareLink>? _links;
  List<AccessEvent> _history = const [];
  Object? _error;
  Invite? _invite;
  bool _busy = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_api != null) return;
    _api = AppScope.of(context).session.api;
    unawaited(_load());
  }

  Future<void> _load() async {
    try {
      final links = await _api!.getLinks();
      final history = await _api!.getAccessHistory();
      if (!mounted) return;
      setState(() {
        _links = links;
        _history = history;
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error);
    }
  }

  /// Runs one change and loads the list again. [conflict] explains a 409.
  Future<void> _change(
    Future<void> Function() action, {
    String? conflict,
  }) async {
    final l10n = AppLocalizations.of(context);
    setState(() => _busy = true);
    try {
      await action();
      await _load();
    } catch (error) {
      if (mounted) {
        showMessage(
          context,
          conflict != null && error is ApiException && error.status == 409
              ? conflict
              : errorText(l10n, error),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createInvite(String role) => _change(() async {
    final invite = await _api!.createInvite(role);
    if (mounted) setState(() => _invite = invite);
  });

  Future<void> _revoke(CareLink link) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await confirm(
      context,
      text: l10n.revokeQuestion,
      action: l10n.stopSharing,
    );
    if (!confirmed || !mounted) return;
    await _change(
      () => _api!.revokeLink(link.id),
      conflict: l10n.lastGuardian,
    );
  }

  String _role(AppLocalizations l10n, String role) =>
      role == 'parent' ? l10n.roleParent : l10n.roleDoctor;

  String? _eventText(AppLocalizations l10n, AccessEvent event) {
    final myId = AppScope.of(context).session.user?.id;
    final mine = event.actorId == myId;
    final roles = {
      for (final link in _links ?? const <CareLink>[]) link.memberId: link.role,
    };
    final role = roles[event.actorId];
    final who = mine
        ? l10n.you
        : role == null
        ? l10n.someone
        : _role(l10n, role);
    final what = switch (event.action) {
      'medical.read' => l10n.eventRead,
      'sharing.invite_created' => l10n.eventInvite,
      'sharing.invite_accepted' ||
      'sharing.link_created' ||
      'sharing.link_reactivated' => l10n.eventLinked,
      'sharing.revoked' => l10n.eventRevoked,
      'sharing.visibility_changed' => l10n.eventAccessChanged,
      // The patient's own diary entries are not shown here.
      _ when event.action.startsWith('health.') && !mine => l10n.eventEdited,
      _ => null,
    };
    return what == null ? null : '$who: $what';
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final links = _links;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.sharingTitle)),
      body: links == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Padding(
                      padding: const EdgeInsets.all(20),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(errorText(l10n, _error!)),
                          const SizedBox(height: 14),
                          FilledButton(
                            onPressed: _load,
                            child: Text(l10n.retry),
                          ),
                        ],
                      ),
                    ),
            )
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.all(20),
                children: [
                  Text(l10n.sharingHint),
                  const SizedBox(height: 16),
                  if (!links.any((link) => link.active))
                    AppCard(child: Text(l10n.sharingEmpty)),
                  for (final link in links.where((link) => link.active)) ...[
                    _linkCard(l10n, link),
                    const SizedBox(height: 10),
                  ],
                  const SizedBox(height: 10),
                  _inviteCard(l10n),
                  const SizedBox(height: 16),
                  _historyCard(l10n),
                ],
              ),
            ),
    );
  }

  Widget _linkCard(AppLocalizations l10n, CareLink link) => AppCard(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          _role(l10n, link.role),
          style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
        ),
        Text(
          l10n.accessSince(date: formatDateTime(context, link.createdAt)),
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
        const SizedBox(height: 10),
        if (link.isParent)
          ChoiceRow<bool>(
            options: {true: l10n.accessFull, false: l10n.accessAlerts},
            selected: link.fullAccess,
            onSelected: (full) {
              if (_busy || full == link.fullAccess) return;
              unawaited(
                _change(() => _api!.setLinkAccess(link.id, full: full)),
              );
            },
          )
        else
          Text(l10n.doctorAccess),
        Align(
          alignment: Alignment.centerRight,
          child: TextButton(
            style: TextButton.styleFrom(foregroundColor: AppColors.danger),
            onPressed: _busy ? null : () => _revoke(link),
            child: Text(l10n.stopSharing),
          ),
        ),
      ],
    ),
  );

  Widget _inviteCard(AppLocalizations l10n) {
    final invite = _invite;
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.inviteTitle),
          Text(l10n.inviteHint),
          const SizedBox(height: 12),
          OutlinedButton(
            onPressed: _busy ? null : () => _createInvite('parent'),
            child: Text(l10n.roleParent),
          ),
          const SizedBox(height: 8),
          OutlinedButton(
            onPressed: _busy ? null : () => _createInvite('doctor'),
            child: Text(l10n.roleDoctor),
          ),
          if (invite != null) ...[
            const SizedBox(height: 14),
            SelectableText(
              invite.code,
              style: const TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
                color: AppColors.primary,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              l10n.inviteExpires(
                time: formatDateTime(context, invite.expiresAt),
              ),
              style: const TextStyle(fontSize: 12, color: AppColors.muted),
            ),
            TextButton.icon(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: invite.code));
                if (mounted) showMessage(context, l10n.copied);
              },
              icon: const Icon(Icons.copy),
              label: Text(l10n.copyCode),
            ),
          ],
        ],
      ),
    );
  }

  Widget _historyCard(AppLocalizations l10n) {
    final lines = [
      for (final event in _history)
        if (_eventText(l10n, event) case final text?) (text: text, at: event.at),
    ];
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.historyTitle),
          if (lines.isEmpty) Text(l10n.historyEmpty),
          for (final line in lines.take(30))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 5),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(line.text),
                  Text(
                    formatDateTime(context, line.at),
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.muted,
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
