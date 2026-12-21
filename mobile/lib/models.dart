/// Data models matching the backend's /v1/plan contract.
class Place {
  final String name;
  final double lat;
  final double lng;
  final String detail; // area and city for search results, e.g. "Connaught Place, New Delhi"
  const Place(this.name, this.lat, this.lng, {this.detail = ''});

  factory Place.fromJson(Map<String, dynamic> j) => Place(
      j['name'] as String, (j['lat'] as num).toDouble(), (j['lng'] as num).toDouble(),
      detail: j['detail'] as String? ?? '');

  Map<String, dynamic> toPoint() => {'lat': lat, 'lng': lng};
}

class ValueRange {
  final double low;
  final double high;
  const ValueRange(this.low, this.high);

  factory ValueRange.fromJson(Map<String, dynamic> j) =>
      ValueRange((j['low'] as num).toDouble(), (j['high'] as num).toDouble());

  String format({String prefix = '', String suffix = ''}) {
    final lo = low.round(), hi = high.round();
    return lo == hi ? '$prefix$lo$suffix' : '$prefix$lo–$hi$suffix';
  }
}

class TripLeg {
  final String mode;
  final double distanceKm;
  final bool heuristic;
  const TripLeg(this.mode, this.distanceKm, this.heuristic);

  factory TripLeg.fromJson(Map<String, dynamic> j) => TripLeg(
      j['mode'] as String, (j['distance_km'] as num).toDouble(), j['heuristic'] as bool? ?? false);
}

class TripOption {
  final String label;
  final List<TripLeg> legs;
  final ValueRange timeMin;
  final ValueRange costPerPerson;
  final double comfort;
  final String tradeoff;
  final DateTime? leaveBy;

  const TripOption({
    required this.label,
    required this.legs,
    required this.timeMin,
    required this.costPerPerson,
    required this.comfort,
    required this.tradeoff,
    this.leaveBy,
  });

  factory TripOption.fromJson(Map<String, dynamic> j) {
    final c = j['candidate'] as Map<String, dynamic>;
    return TripOption(
      label: c['label'] as String,
      legs: (c['legs'] as List).map((l) => TripLeg.fromJson(l as Map<String, dynamic>)).toList(),
      timeMin: ValueRange.fromJson(c['time_min'] as Map<String, dynamic>),
      costPerPerson: ValueRange.fromJson(c['cost_per_person'] as Map<String, dynamic>),
      comfort: (c['comfort'] as num).toDouble(),
      tradeoff: j['tradeoff'] as String,
      leaveBy: c['leave_by'] == null ? null : DateTime.parse(c['leave_by'] as String).toLocal(),
    );
  }
}

class PlanResult {
  final String? notice;
  final List<String> vetoedModes;
  final List<TripOption> options;
  final List<TripOption> closestMisses;
  final String? failedLimit;

  const PlanResult(this.notice, this.vetoedModes, this.options, this.closestMisses, this.failedLimit);

  factory PlanResult.fromJson(Map<String, dynamic> j) => PlanResult(
        j['notice'] as String?,
        (j['vetoed_modes'] as List).cast<String>(),
        (j['options'] as List).map((o) => TripOption.fromJson(o as Map<String, dynamic>)).toList(),
        (j['closest_misses'] as List).map((o) => TripOption.fromJson(o as Map<String, dynamic>)).toList(),
        j['failed_limit'] as String?,
      );
}
