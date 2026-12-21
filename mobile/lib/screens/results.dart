import 'package:flutter/material.dart';

import '../models.dart';

class ResultsScreen extends StatelessWidget {
  final PlanResult result;
  const ResultsScreen({super.key, required this.result});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Alternatives')),
      // An explicit padding replaces the safe-area padding ListView would add, so add the system
      // navigation bar back in: Android draws apps edge-to-edge, behind the bar.
      body: ListView(
          padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + MediaQuery.paddingOf(context).bottom),
          children: [
        if (result.notice != null)
          Card(
            color: theme.colorScheme.secondaryContainer,
            child: ListTile(
              leading: const Icon(Icons.info_outline),
              title: Text(result.notice!),
              subtitle: const Text('Figures are estimated ranges.'),
            ),
          ),
        if (result.vetoedModes.isNotEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text('Left out because of conditions: ${result.vetoedModes.map(_modeName).join(', ')}',
                style: theme.textTheme.bodySmall),
          ),
        if (result.options.isEmpty) ...[
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 12),
            child: Text('No route meets all your limits. ${result.failedLimit ?? ''}',
                style: theme.textTheme.titleMedium),
          ),
          if (result.closestMisses.isNotEmpty) Text('Closest options', style: theme.textTheme.titleSmall),
          ...result.closestMisses.map((o) => _OptionCard(option: o, muted: true)),
        ] else
          ...result.options.map((o) => _OptionCard(option: o)),
      ]),
    );
  }
}

String _modeName(String m) => m.replaceAll('_', ' ');

class _OptionCard extends StatelessWidget {
  final TripOption option;
  final bool muted;
  const _OptionCard({required this.option, this.muted = false});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final leave = option.leaveBy;
    return Card(
      elevation: muted ? 0 : 1,
      margin: const EdgeInsets.symmetric(vertical: 6),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(option.label, style: theme.textTheme.titleMedium),
          const SizedBox(height: 6),
          Wrap(spacing: 16, children: [
            Text(option.costPerPerson.format(prefix: '₹')),
            Text(option.timeMin.format(suffix: ' min')),
            Text('comfort ${option.comfort.toStringAsFixed(2)}'),
          ]),
          const SizedBox(height: 6),
          Text(option.tradeoff, style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.primary)),
          if (leave != null)
            Text('Leave by ${TimeOfDay.fromDateTime(leave).format(context)}', style: theme.textTheme.bodySmall),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            children: option.legs
                .map((l) => Chip(
                      visualDensity: VisualDensity.compact,
                      label: Text('${_modeName(l.mode)} ${l.distanceKm.toStringAsFixed(1)} km'
                          '${l.heuristic ? ' (est.)' : ''}'),
                    ))
                .toList(),
          ),
        ]),
      ),
    );
  }
}
