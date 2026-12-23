import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:travel_assistant/models.dart';
import 'package:travel_assistant/screens/results.dart';

void main() {
  testWidgets('a card keeps its summary and lists the steps with map links', (tester) async {
    tester.view.physicalSize = const Size(360, 780); // a phone-width screen: overflow fails the test
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final option = TripOption(
      label: 'Walk + Metro (Yellow line) + Bike taxi',
      legs: const [
        TripLeg('walk', 1.4, false,
            timeMin: ValueRange(17, 20), toName: 'IFFCO Chowk', endLat: 28.47, endLng: 77.07),
        TripLeg('metro', 20.1, false,
            timeMin: ValueRange(34, 42), line: 'Yellow line', fromName: 'IFFCO Chowk', toName: 'INA',
            endLat: 28.57, endLng: 77.2),
        TripLeg('bike_taxi', 15.7, false,
            timeMin: ValueRange(28, 45), traffic: 'live', fromName: 'INA', endLat: 28.57, endLng: 77.32),
      ],
      timeMin: const ValueRange(79, 107),
      costPerPerson: const ValueRange(179, 240),
      comfort: 0.61,
      tradeoff: '₹140 cheaper, 30 min slower',
    );
    await tester.pumpWidget(MaterialApp(
        home: ResultsScreen(
            result: PlanResult(null, const [], [option], const [], null),
            origin: 'DLF Galleria Market',
            destination: 'Noida Sector 18')));

    for (final text in [
      'Walk + Metro (Yellow line) + Bike taxi', '₹179–240', '79–107 min', 'comfort 0.61',
      '₹140 cheaper, 30 min slower', // summary, as before
      'Walk 1.4 km to IFFCO Chowk for 17–20 min',
      'Metro (Yellow line) 20.1 km to INA for 34–42 min',
      'Bike taxi 15.7 km from INA to Noida Sector 18 for 28–45 min',
    ]) {
      expect(find.text(text, findRichText: true), findsOneWidget, reason: text);
    }
    expect(find.byIcon(Icons.map_outlined), findsNWidgets(3));
  });
}
