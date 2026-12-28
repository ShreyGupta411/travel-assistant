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
  final String? traffic; // "live" or "typical" when the time comes from a traffic service
  final ValueRange? timeMin; // includes waiting for the vehicle
  final String? line; // e.g. "Yellow line"
  final String? fromName; // stop names; null at the trip's own origin or destination
  final String? toName;
  final double? endLat; // where the leg ends, for a map link
  final double? endLng;
  const TripLeg(this.mode, this.distanceKm, this.heuristic,
      {this.traffic, this.timeMin, this.line, this.fromName, this.toName, this.endLat, this.endLng});

  factory TripLeg.fromJson(Map<String, dynamic> j) => TripLeg(
      j['mode'] as String, (j['distance_km'] as num).toDouble(), j['heuristic'] as bool? ?? false,
      traffic: j['traffic'] as String?,
      timeMin: j['time_min'] == null ? null : ValueRange.fromJson(j['time_min'] as Map<String, dynamic>),
      line: j['line'] as String?,
      fromName: j['from_name'] as String?,
      toName: j['to_name'] as String?,
      endLat: (j['end']?['lat'] as num?)?.toDouble(),
      endLng: (j['end']?['lng'] as num?)?.toDouble());

  bool get isRoad => mode == 'cab' || mode == 'auto' || mode == 'bike_taxi';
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

/// One leg as the traveller reads it, e.g. "Walk 1.4 km to IFFCO Chowk for 17–20 min". The place where
/// it ends is kept apart so the app can make it a map link.
class TripStep {
  final TripLeg leg;
  final String before;
  final String? place;
  final String after;
  final String note; // what the minutes rest on; may be empty
  const TripStep(this.leg, this.before, this.place, this.after, this.note);

  String get text => '$before${place ?? ''}$after';
  bool get hasMap => place != null && leg.endLat != null && leg.endLng != null;
}

/// Steps for a route. The ends of the trip take the names the traveller picked. Road legs always say
/// where to board; other legs only when it is not where the previous step ended.
List<TripStep> stepsFor(List<TripLeg> legs, {required String origin, required String destination}) {
  final steps = <TripStep>[];
  String? previousEnd;
  for (var i = 0; i < legs.length; i++) {
    final l = legs[i];
    final from = l.fromName ?? (i == 0 ? origin : previousEnd);
    final to = l.toName ?? (i == legs.length - 1 ? destination : null);
    final mode = l.mode.replaceAll('_', ' ');
    final sayFrom = from != null && (l.isRoad || (i > 0 && from != previousEnd));
    final before = '${mode[0].toUpperCase()}${mode.substring(1)}'
        '${l.line == null ? '' : ' (${l.line})'}'
        ' ${l.distanceKm.toStringAsFixed(1)} km${l.heuristic ? ' (est.)' : ''}'
        '${sayFrom ? ' from $from' : ''}'
        '${to == null ? '' : ' to '}';
    final after = l.timeMin == null ? '' : ' for ${l.timeMin!.format(suffix: ' min')}';
    final note = [
      if (l.timeMin != null && l.mode != 'walk') 'includes waiting',
      if (l.traffic != null) '${l.traffic} traffic',
    ].join(' · ');
    steps.add(TripStep(l, before, to, after, note));
    previousEnd = to;
  }
  return steps;
}

class PlanResult {
  final String? notice;
  final List<String> vetoedModes;
  final List<TripOption> options;
  final List<TripOption> closestMisses;
  final String? failedLimit;
  final String? attribution; // data credit that must be shown when set

  const PlanResult(this.notice, this.vetoedModes, this.options, this.closestMisses, this.failedLimit,
      {this.attribution});

  factory PlanResult.fromJson(Map<String, dynamic> j) => PlanResult(
        j['notice'] as String?,
        (j['vetoed_modes'] as List).cast<String>(),
        (j['options'] as List).map((o) => TripOption.fromJson(o as Map<String, dynamic>)).toList(),
        (j['closest_misses'] as List).map((o) => TripOption.fromJson(o as Map<String, dynamic>)).toList(),
        j['failed_limit'] as String?,
        attribution: j['attribution'] as String?,
      );
}
