import 'package:flutter_test/flutter_test.dart';
import 'package:travel_assistant/models.dart';

void main() {
  test('ValueRange formats a range and a single value', () {
    expect(const ValueRange(40, 52).format(suffix: ' min'), '40–52 min');
    expect(const ValueRange(43, 43).format(prefix: '₹'), '₹43');
  });

  test('PlanResult parses the backend response', () {
    final r = PlanResult.fromJson({
      'notice': 'Using Available Sources instead of Live data',
      'vetoed_modes': ['bike_taxi'],
      'options': [
        {
          'tradeoff': '₹277 cheaper, 6 min slower, less comfortable',
          'candidate': {
            'label': 'Auto + Metro + Auto',
            'legs': [
              {'mode': 'auto', 'distance_km': 1.2, 'heuristic': true},
              {'mode': 'cab', 'distance_km': 9.4, 'traffic': 'live'}
            ],
            'time_min': {'low': 37, 'high': 60},
            'cost_per_person': {'low': 97, 'high': 109},
            'comfort': 0.67,
            'leave_by': null
          }
        }
      ],
      'closest_misses': [],
      'failed_limit': null,
      'attribution': 'Traffic: © TomTom'
    });
    expect(r.options.single.label, 'Auto + Metro + Auto');
    expect(r.vetoedModes, ['bike_taxi']);
    expect(r.options.single.legs.map((l) => l.traffic), [null, 'live']);
    expect(r.attribution, 'Traffic: © TomTom');
  });

  test('steps name each station, the line, the minutes and where to board', () {
    final legs = [
      {'mode': 'walk', 'distance_km': 1.4, 'time_min': {'low': 17, 'high': 20}, 'from_name': null,
        'to_name': 'IFFCO Chowk', 'end': {'lat': 28.47, 'lng': 77.07}},
      {'mode': 'metro', 'distance_km': 20.1, 'time_min': {'low': 34, 'high': 42}, 'line': 'Yellow line',
        'from_name': 'IFFCO Chowk', 'to_name': 'INA', 'end': {'lat': 28.57, 'lng': 77.2}},
      {'mode': 'bike_taxi', 'distance_km': 15.7, 'time_min': {'low': 28, 'high': 45}, 'traffic': 'live',
        'from_name': 'INA', 'end': {'lat': 28.57, 'lng': 77.32}},
    ].map(TripLeg.fromJson).toList();
    final steps = stepsFor(legs, origin: 'DLF Galleria', destination: 'Noida Sector 18');
    expect(steps.map((s) => s.text), [
      'Walk 1.4 km to IFFCO Chowk for 17–20 min',
      'Metro (Yellow line) 20.1 km to INA for 34–42 min',
      'Bike taxi 15.7 km from INA to Noida Sector 18 for 28–45 min',
    ]);
    expect(steps.map((s) => s.note), ['', 'includes waiting', 'includes waiting · live traffic']);
    expect(steps.every((s) => s.hasMap), true);
  });

  test('steps without station data stay readable and have no map link', () {
    final legs = [
      {'mode': 'walk', 'distance_km': 0.7, 'heuristic': true},
      {'mode': 'metro', 'distance_km': 12.0, 'heuristic': true},
      {'mode': 'walk', 'distance_km': 0.7, 'heuristic': true},
    ].map(TripLeg.fromJson).toList();
    final steps = stepsFor(legs, origin: 'Home', destination: 'Office');
    expect(steps.map((s) => s.text),
        ['Walk 0.7 km (est.)', 'Metro 12.0 km (est.)', 'Walk 0.7 km (est.) to Office']);
    expect(steps.any((s) => s.hasMap), false);
  });
}
