import 'dart:async';

import 'package:flutter/material.dart';

import '../api/client.dart';
import '../models.dart';

/// Full-screen place search for the From and To fields. Shows saved places until the user types,
/// then searches as they type (debounced). Pops with the chosen [Place].
class PlaceSearchScreen extends StatefulWidget {
  final String title;
  final ApiClient api;
  final List<Place> saved;
  const PlaceSearchScreen({super.key, required this.title, required this.api, required this.saved});

  @override
  State<PlaceSearchScreen> createState() => _PlaceSearchScreenState();
}

class _PlaceSearchScreenState extends State<PlaceSearchScreen> {
  static const _debounce = Duration(milliseconds: 300);

  final _query = TextEditingController();
  Timer? _timer;
  int _requestId = 0; // drops answers to older queries that arrive late
  List<Place>? _results; // null: show saved places
  bool _loading = false;
  String? _error;

  @override
  void dispose() {
    _timer?.cancel();
    _query.dispose();
    super.dispose();
  }

  void _onChanged(String text) {
    _timer?.cancel();
    if (text.trim().length < 2) {
      setState(() {
        _results = null;
        _loading = false;
        _error = null;
      });
      return;
    }
    _timer = Timer(_debounce, () => _search(text.trim()));
  }

  Future<void> _search(String q) async {
    final id = ++_requestId;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final found = await widget.api.searchPlaces(q);
      if (!mounted || id != _requestId) return;
      setState(() {
        _results = found;
        _loading = false;
      });
    } catch (e) {
      if (!mounted || id != _requestId) return;
      setState(() {
        _loading = false;
        _error = 'Search failed. Check the connection and try again.';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final showing = _results ?? widget.saved;
    final bottom = MediaQuery.paddingOf(context).bottom;
    return Scaffold(
      appBar: AppBar(
        title: TextField(
          controller: _query,
          autofocus: true,
          textInputAction: TextInputAction.search,
          decoration: InputDecoration(hintText: widget.title, border: InputBorder.none),
          onChanged: _onChanged,
          onSubmitted: (t) {
            if (t.trim().length >= 2) _search(t.trim());
          },
        ),
        actions: [
          if (_query.text.isNotEmpty)
            IconButton(
              tooltip: 'Clear',
              icon: const Icon(Icons.close),
              onPressed: () {
                _query.clear();
                _onChanged('');
              },
            ),
        ],
        bottom: _loading
            ? const PreferredSize(preferredSize: Size.fromHeight(2), child: LinearProgressIndicator())
            : null,
      ),
      body: _error != null
          ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)))
          : (_results != null && _results!.isEmpty)
              ? const Center(child: Text('No places found in Delhi NCR'))
              : ListView.builder(
                  padding: EdgeInsets.only(bottom: bottom),
                  itemCount: showing.length + (_results == null ? 1 : 0),
                  itemBuilder: (context, i) {
                    if (_results == null && i == 0) {
                      return const Padding(
                        padding: EdgeInsets.fromLTRB(16, 16, 16, 4),
                        child: Text('Saved places', style: TextStyle(fontWeight: FontWeight.w600)),
                      );
                    }
                    final p = showing[_results == null ? i - 1 : i];
                    return ListTile(
                      leading: Icon(p.detail == 'Saved place' || _results == null
                          ? Icons.bookmark_outline
                          : Icons.place_outlined),
                      title: Text(p.name),
                      subtitle: p.detail.isEmpty ? null : Text(p.detail),
                      onTap: () => Navigator.of(context).pop(p),
                    );
                  },
                ),
    );
  }
}
