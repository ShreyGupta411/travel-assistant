import 'dart:convert';

import 'package:http/http.dart' as http;

import '../models.dart';

/// Backend address. Default works with `adb reverse tcp:8000 tcp:8000` over USB.
/// Over Wi-Fi, run with: --dart-define=API_BASE_URL=http://<your-mac-ip>:8000
const String apiBaseUrl =
    String.fromEnvironment('API_BASE_URL', defaultValue: 'http://localhost:8000');

class ApiClient {
  final String baseUrl;
  final String userId;
  final http.Client _http;

  ApiClient({this.baseUrl = apiBaseUrl, this.userId = 'test-user', http.Client? client})
      : _http = client ?? http.Client();

  Map<String, String> get _headers =>
      {'Content-Type': 'application/json', 'X-User-Id': userId};

  Future<List<Place>> places() async {
    final r = await _http
        .get(Uri.parse('$baseUrl/v1/places'), headers: _headers)
        .timeout(const Duration(seconds: 8));
    _check(r);
    final list = jsonDecode(utf8.decode(r.bodyBytes)) as List;
    return list.map((p) => Place.fromJson(p as Map<String, dynamic>)).toList();
  }

  /// Saved places and OpenStreetMap places in Delhi NCR matching [query] (at least 2 characters).
  Future<List<Place>> searchPlaces(String query) async {
    final uri = Uri.parse('$baseUrl/v1/places/search').replace(queryParameters: {'q': query});
    final r = await _http.get(uri, headers: _headers).timeout(const Duration(seconds: 6));
    _check(r);
    final list = jsonDecode(utf8.decode(r.bodyBytes)) as List;
    return list.map((p) => Place.fromJson(p as Map<String, dynamic>)).toList();
  }

  Future<PlanResult> plan(Map<String, dynamic> request) async {
    final r = await _http
        .post(Uri.parse('$baseUrl/v1/plan'), headers: _headers, body: jsonEncode(request))
        .timeout(const Duration(seconds: 15));
    _check(r);
    return PlanResult.fromJson(jsonDecode(utf8.decode(r.bodyBytes)) as Map<String, dynamic>);
  }

  void _check(http.Response r) {
    if (r.statusCode != 200) {
      throw Exception('Server returned ${r.statusCode}: ${utf8.decode(r.bodyBytes)}');
    }
  }
}
