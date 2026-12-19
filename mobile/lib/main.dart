import 'package:flutter/material.dart';

import 'screens/trip_request.dart';

void main() => runApp(const TravelAssistantApp());

class TravelAssistantApp extends StatelessWidget {
  const TravelAssistantApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Travel assistant',
      theme: ThemeData(colorSchemeSeed: const Color(0xFF1D6E5A), useMaterial3: true),
      home: const TripRequestScreen(),
    );
  }
}
