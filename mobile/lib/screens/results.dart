import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../models.dart';

class ResultsScreen extends StatelessWidget {
  final PlanResult result;
  final String origin; // names the traveller picked
  final String destination;
  const ResultsScreen({super.key, required this.result, required this.origin, required this.destination});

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
          ...result.closestMisses.map((o) => _OptionCard(option: o, origin: origin, destination: destination, muted: true)),
        ] else
          ...result.options.map((o) => _OptionCard(option: o, origin: origin, destination: destination)),
        if (result.attribution != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(result.attribution!, style: theme.textTheme.bodySmall),
          ),
      ]),
    );
  }
}

String _modeName(String m) => m.replaceAll('_', ' ');

class _OptionCard extends StatelessWidget {
  final TripOption option;
  final String origin;
  final String destination;
  final bool muted;
  const _OptionCard({required this.option, required this.origin, required this.destination, this.muted = false});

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
          for (final step in stepsFor(option.legs, origin: origin, destination: destination)) _StepRow(step: step),
        ]),
      ),
    );
  }
}

const _modeIcons = {
  'walk': Icons.directions_walk,
  'metro': Icons.directions_subway,
  'bus': Icons.directions_bus,
  'auto': Icons.electric_rickshaw,
  'cab': Icons.local_taxi,
  'bike_taxi': Icons.two_wheeler,
};

/// One step of a route. Tapping it opens the place where the step ends in the phone's map app.
class _StepRow extends StatelessWidget {
  final TripStep step;
  const _StepRow({required this.step});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return InkWell(
      onTap: step.hasMap ? () => _openMap(context) : null,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(children: [
          Icon(_modeIcons[step.leg.mode] ?? Icons.arrow_forward, size: 20),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text.rich(TextSpan(children: [
                TextSpan(text: step.before),
                TextSpan(
                    text: step.place,
                    style: step.hasMap
                        ? TextStyle(color: theme.colorScheme.primary, decoration: TextDecoration.underline)
                        : null),
                TextSpan(text: step.after),
              ])),
              if (step.note.isNotEmpty) Text(step.note, style: theme.textTheme.bodySmall),
            ]),
          ),
          if (step.hasMap)
            Padding(
              padding: const EdgeInsets.only(left: 8),
              child: Icon(Icons.map_outlined,
                  size: 20, color: theme.colorScheme.primary, semanticLabel: 'Open ${step.place} in maps'),
            ),
        ]),
      ),
    );
  }

  Future<void> _openMap(BuildContext context) async {
    final messenger = ScaffoldMessenger.of(context);
    final at = '${step.leg.endLat},${step.leg.endLng}';
    // geo: opens whichever map app the phone uses, with the name on the pin; iOS lacks it.
    final links = [
      Uri.parse('geo:$at?q=$at(${Uri.encodeComponent(step.place!)})'),
      Uri.parse('https://www.google.com/maps/search/?api=1&query=$at'),
    ];
    for (final link in links) {
      try {
        if (await launchUrl(link, mode: LaunchMode.externalApplication)) return;
      } on PlatformException {
        continue;
      }
    }
    messenger.showSnackBar(const SnackBar(content: Text('No map app could open this place.')));
  }
}
