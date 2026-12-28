import 'package:flutter/material.dart';

import '../api/client.dart';
import '../models.dart';
import 'place_search.dart';
import 'results.dart';

const _modes = ['cab', 'auto', 'bike_taxi', 'metro', 'bus'];

class TripRequestScreen extends StatefulWidget {
  const TripRequestScreen({super.key});

  @override
  State<TripRequestScreen> createState() => _TripRequestScreenState();
}

class _TripRequestScreenState extends State<TripRequestScreen> {
  final _api = ApiClient();
  List<Place> _places = [];
  Place? _from;
  Place? _to;
  String? _loadError;

  double _costMax = 400;
  double _timeMax = 60;
  double _comfortMin = 0.4;
  int _groupSize = 1;
  bool _arriveBy = false;
  TimeOfDay _arriveAt = const TimeOfDay(hour: 9, minute: 30);
  bool _raining = false;

  bool _useBaseline = true;
  String _baselineMode = 'cab';
  final _baselineCost = TextEditingController(text: '380');
  final _baselineTime = TextEditingController(text: '42');
  double _baselineComfort = 0.9;

  bool _busy = false;
  String? _formError;

  @override
  void initState() {
    super.initState();
    _loadPlaces();
  }

  @override
  void dispose() {
    _baselineCost.dispose();
    _baselineTime.dispose();
    super.dispose();
  }

  Future<void> _loadPlaces() async {
    setState(() => _loadError = null);
    try {
      final p = await _api.places();
      setState(() {
        _places = p;
        _from = p.isNotEmpty ? p[0] : null;
        _to = p.length > 3 ? p[3] : null;
      });
    } catch (e) {
      setState(() => _loadError = 'Cannot reach the server at $apiBaseUrl.\n$e');
    }
  }

  DateTime _arrivalDateTime() {
    final now = DateTime.now();
    var t = DateTime(now.year, now.month, now.day, _arriveAt.hour, _arriveAt.minute);
    if (t.isBefore(now)) t = t.add(const Duration(days: 1));
    return t;
  }

  Map<String, dynamic>? _buildRequest() {
    if (_from == null || _to == null) {
      _formError = 'Choose both places.';
      return null;
    }
    if (_from!.lat == _to!.lat && _from!.lng == _to!.lng) {
      _formError = 'Origin and destination must be different.';
      return null;
    }
    Map<String, dynamic>? baseline;
    if (_useBaseline) {
      final cost = double.tryParse(_baselineCost.text);
      final time = double.tryParse(_baselineTime.text);
      if (cost == null || cost <= 0 || time == null || time <= 0) {
        _formError = 'Enter your current cost and time as positive numbers.';
        return null;
      }
      baseline = {'mode': _baselineMode, 'cost': cost, 'time_min': time, 'comfort': _baselineComfort};
    }
    _formError = null;
    return {
      'origin': _from!.toPoint(),
      'destination': _to!.toPoint(),
      'time_mode': _arriveBy ? 'arrive_by' : 'now',
      if (_arriveBy) 'time': _arrivalDateTime().toIso8601String(),
      'limits': {'cost_max': _costMax, 'time_max_min': _timeMax, 'comfort_min': _comfortMin},
      if (baseline != null) 'baseline': baseline,
      'group_size': _groupSize,
      'weather': {'raining': _raining},
    };
  }

  Future<void> _submit() async {
    final req = _buildRequest();
    if (req == null) {
      setState(() {});
      return;
    }
    final from = _from!.name, to = _to!.name;
    setState(() => _busy = true);
    try {
      final result = await _api.plan(req);
      if (!mounted) return;
      Navigator.of(context).push(MaterialPageRoute(builder: (_) => ResultsScreen(result: result, origin: from, destination: to)));
    } catch (e) {
      setState(() => _formError = 'Request failed: $e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Tappable field that opens place search; shows the chosen place's name and area.
  Widget _placeField(String label, Place? value, ValueChanged<Place> onChanged) {
    return InkWell(
      borderRadius: BorderRadius.circular(4),
      onTap: () async {
        final picked = await Navigator.of(context).push<Place>(MaterialPageRoute(
            builder: (_) => PlaceSearchScreen(
                title: label == 'From' ? 'Search starting point' : 'Search destination',
                api: _api,
                saved: _places)));
        if (picked != null) setState(() => onChanged(picked));
      },
      child: InputDecorator(
        decoration: InputDecoration(
            labelText: label,
            border: const OutlineInputBorder(),
            suffixIcon: const Icon(Icons.search)),
        child: value == null
            ? Text('Search a place', style: TextStyle(color: Theme.of(context).hintColor))
            : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(value.name, overflow: TextOverflow.ellipsis),
                if (value.detail.isNotEmpty && value.detail != 'Saved place')
                  Text(value.detail,
                      overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.bodySmall),
              ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_loadError != null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Find a better route')),
        body: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text(_loadError!, textAlign: TextAlign.center),
            const SizedBox(height: 16),
            FilledButton(onPressed: _loadPlaces, child: const Text('Retry')),
          ]),
        ),
      );
    }
    if (_places.isEmpty) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Find a better route')),
      // An explicit padding replaces the safe-area padding ListView would add, so add the system
      // navigation bar back in: Android draws apps edge-to-edge, behind the bar.
      body: ListView(
          padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + MediaQuery.paddingOf(context).bottom),
          children: [
        _placeField('From', _from, (p) => _from = p),
        const SizedBox(height: 12),
        _placeField('To', _to, (p) => _to = p),
        const SizedBox(height: 16),
        SegmentedButton<bool>(
          segments: const [
            ButtonSegment(value: false, label: Text('Leave now')),
            ButtonSegment(value: true, label: Text('Arrive by')),
          ],
          selected: {_arriveBy},
          onSelectionChanged: (s) => setState(() => _arriveBy = s.first),
        ),
        if (_arriveBy)
          ListTile(
            title: const Text('Arrival time'),
            trailing: Text(_arriveAt.format(context)),
            onTap: () async {
              final t = await showTimePicker(context: context, initialTime: _arriveAt);
              if (t != null) setState(() => _arriveAt = t);
            },
          ),
        const Divider(height: 32),
        Text('Your limits', style: Theme.of(context).textTheme.titleMedium),
        _slider('Max cost per person', '₹${_costMax.round()}', _costMax, 50, 1000, 19,
            (v) => _costMax = v),
        _slider('Max time', '${_timeMax.round()} min', _timeMax, 10, 150, 28, (v) => _timeMax = v),
        _slider('Min comfort', _comfortMin.toStringAsFixed(2), _comfortMin, 0, 1, 20,
            (v) => _comfortMin = v),
        Row(children: [
          const Expanded(child: Text('Travellers')),
          IconButton(
              onPressed: _groupSize > 1 ? () => setState(() => _groupSize--) : null,
              icon: const Icon(Icons.remove)),
          Text('$_groupSize'),
          IconButton(
              onPressed: _groupSize < 8 ? () => setState(() => _groupSize++) : null,
              icon: const Icon(Icons.add)),
        ]),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Raining (test switch)'),
          value: _raining,
          onChanged: (v) => setState(() => _raining = v),
        ),
        const Divider(height: 32),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Compare with how I travel now'),
          value: _useBaseline,
          onChanged: (v) => setState(() => _useBaseline = v),
        ),
        if (_useBaseline) ...[
          DropdownButtonFormField<String>(
            value: _baselineMode,
            decoration: const InputDecoration(labelText: 'Current mode', border: OutlineInputBorder()),
            items: _modes.map((m) => DropdownMenuItem(value: m, child: Text(m.replaceAll('_', ' ')))).toList(),
            onChanged: (m) => setState(() => _baselineMode = m ?? 'cab'),
          ),
          const SizedBox(height: 12),
          Row(children: [
            Expanded(
                child: TextField(
                    controller: _baselineCost,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(labelText: 'Cost ₹', border: OutlineInputBorder()))),
            const SizedBox(width: 12),
            Expanded(
                child: TextField(
                    controller: _baselineTime,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(labelText: 'Time min', border: OutlineInputBorder()))),
          ]),
          _slider('Its comfort', _baselineComfort.toStringAsFixed(2), _baselineComfort, 0, 1, 20,
              (v) => _baselineComfort = v),
        ],
        if (_formError != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_formError!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
        const SizedBox(height: 16),
        FilledButton(
          onPressed: _busy ? null : _submit,
          child: _busy
              ? const SizedBox(height: 20, width: 20, child: CircularProgressIndicator(strokeWidth: 2))
              : const Text('Find alternatives'),
        ),
      ]),
    );
  }

  Widget _slider(String label, String shown, double value, double min, double max, int divisions,
      ValueChanged<double> set) {
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [Expanded(child: Text(label)), Text(shown)]),
      Slider(
        value: value,
        min: min,
        max: max,
        divisions: divisions,
        onChanged: (v) => setState(() => set(v)),
      ),
    ]);
  }
}
