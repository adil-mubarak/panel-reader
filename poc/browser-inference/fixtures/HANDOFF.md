# Synthetic geometry fixture handoff

These inputs are deterministic synthetic geometry and browser/API contract fixtures. They contain abstract grayscale shapes only; they are not real comic pages and must not be used to claim detector accuracy.

`generate_fixtures.py` writes the four PNG inputs and `poc/browser-inference/tests/fixtures/panel_geometry_manifest.json`. The manifest records page dimensions, content type, reading direction, golden normalized boxes/polygons, sequential reading order, and synthetic provenance.

Regenerate and verify from the repository root:

```sh
python3 poc/browser-inference/fixtures/generate_fixtures.py
python3 -m unittest discover -s poc/browser-inference/tests -v
```

The tests validate fixture metadata, geometry bounds and tolerance, Western LTR/Manga RTL/Webtoon vertical order, the concave polygon touching normalized page edges, PNG dimensions, and byte-for-byte regeneration. They do not invoke a detector or compare model accuracy.
