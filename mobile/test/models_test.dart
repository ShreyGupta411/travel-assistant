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
              {'mode': 'auto', 'distance_km': 1.2, 'heuristic': true}
            ],
            'time_min': {'low': 37, 'high': 60},
            'cost_per_person': {'low': 97, 'high': 109},
            'comfort': 0.67,
            'leave_by': null
          }
        }
      ],
      'closest_misses': [],
      'failed_limit': null
    });
    expect(r.options.single.label, 'Auto + Metro + Auto');
    expect(r.vetoedModes, ['bike_taxi']);
  });
}
