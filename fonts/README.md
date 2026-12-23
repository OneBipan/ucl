# UCL font library (vendored, 2026-12-23)

42 static TTF files, 26 typeface families, 6.6 MB, all SIL OFL 1.1 or Apache 2.0. Licence texts: `licenses/<family id>-OFL.txt`
or `-LICENSE.txt` (Apache). Registry with ids, libass family/weight, sha256, source and how each file was made:
`presets/_default/fonts.json`. Installed on the runner from this checkout by `python -m bulk.fonts` (no download).

- Upstream static files (unmodified): Montserrat (JulietaUla/Montserrat), Poppins, Anton, Bebas Neue, Archivo Black,
  Barlow Condensed, DM Serif Display, Instrument Serif, Permanent Marker, Caveat Brush, Kalam, Bangers, Luckiest Guy
  (google/fonts).
- Static instances of google/fonts variable fonts, made with fontTools `varLib.instancer` (`tools/build_fonts.py`):
  Inter, DM Sans, Manrope, Plus Jakarta Sans, Outfit, Sora, Oswald, Bricolage Grotesque, Nunito, Fredoka, Baloo 2,
  Fraunces, JetBrains Mono. None of their OFL texts reserves a font name. Name table set per weight (Bold = RIBBI
  family + Bold; other weights = "<Family> <Weight>"), PostScript name = file stem.
- Left out: Playfair Display (its OFL reserves the name and Google ships it variable-only, so a static instance could
  not keep the name).

Add a font: put the TTF + licence here, add an entry to fonts.json (id, family, typo_family, file, repo_file,
ass_family = name ID 1, weight = OS/2 usWeightClass, licence, licence_file, sha256), run
`python -m unittest bulk.tests.test_style_library`, and render the fonts sheet to check libass picks it.
