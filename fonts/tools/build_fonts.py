"""Build the vendored font library for ucl (fonts/ in the repo): download open-licence fonts from google/fonts (raw files)
and the Montserrat upstream repo, instance variable fonts to static weights with fontTools (names set per weight so libass
selects them by \\fn<ass_family> + \\b<weight>), copy licence texts, write presets/_default/fonts.json entries.
usage: python3 fonts/tools/build_fonts.py <repo>   (needs fontTools; downloads to fonts/tools/dl, not committed)
Re-running re-instances the variable fonts: new bytes -> regenerate the sha256 in presets/_default/fonts.json."""
import hashlib, json, os, re, shutil, sys, urllib.request
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

REPO = sys.argv[1]
FD = os.path.join(REPO, "fonts"); LD = os.path.join(FD, "licenses"); os.makedirs(LD, exist_ok=True)
DL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dl"); os.makedirs(DL, exist_ok=True)
GF = "https://raw.githubusercontent.com/google/fonts/main/"
MS = "https://raw.githubusercontent.com/JulietaUla/Montserrat/master/fonts/ttf/"
WN = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black"}

# (id prefix, family, category, google dir, licence file in that dir, spec)
#   spec static: [(weight, url)]   spec variable: (vf filename, [weights], {other axes pinned})
LIB = [
    ("montserrat", "Montserrat", "clean_sans", "ofl/montserrat", "OFL.txt", ("static", [(700, None), (800, MS + "Montserrat-ExtraBold.ttf"), (900, MS + "Montserrat-Black.ttf")])),
    ("inter", "Inter", "clean_sans", "ofl/inter", "OFL.txt", ("var", "Inter[opsz,wght].ttf", [700, 800, 900], {"opsz": 32})),
    ("poppins", "Poppins", "clean_sans", "ofl/poppins", "OFL.txt", ("static", [(700, "Poppins-Bold.ttf"), (800, "Poppins-ExtraBold.ttf"), (900, "Poppins-Black.ttf")])),
    ("dm_sans", "DM Sans", "clean_sans", "ofl/dmsans", "OFL.txt", ("var", "DMSans[opsz,wght].ttf", [700, 900], {"opsz": 24})),
    ("manrope", "Manrope", "clean_sans", "ofl/manrope", "OFL.txt", ("var", "Manrope[wght].ttf", [700, 800], {})),
    ("plus_jakarta_sans", "Plus Jakarta Sans", "clean_sans", "ofl/plusjakartasans", "OFL.txt", ("var", "PlusJakartaSans[wght].ttf", [700, 800], {})),
    ("outfit", "Outfit", "clean_sans", "ofl/outfit", "OFL.txt", ("var", "Outfit[wght].ttf", [700, 900], {})),
    ("sora", "Sora", "clean_sans", "ofl/sora", "OFL.txt", ("var", "Sora[wght].ttf", [700, 800], {})),
    ("anton", "Anton", "display", "ofl/anton", "OFL.txt", ("static", [(400, "Anton-Regular.ttf")])),
    ("bebas_neue", "Bebas Neue", "display", "ofl/bebasneue", "OFL.txt", ("static", [(400, "BebasNeue-Regular.ttf")])),
    ("oswald", "Oswald", "display", "ofl/oswald", "OFL.txt", ("var", "Oswald[wght].ttf", [700], {})),
    ("archivo_black", "Archivo Black", "display", "ofl/archivoblack", "OFL.txt", ("static", [(400, "ArchivoBlack-Regular.ttf")])),
    ("bricolage_grotesque", "Bricolage Grotesque", "display", "ofl/bricolagegrotesque", "OFL.txt", ("var", "BricolageGrotesque[opsz,wdth,wght].ttf", [800], {"opsz": 48, "wdth": 100})),
    ("barlow_condensed", "Barlow Condensed", "display", "ofl/barlowcondensed", "OFL.txt", ("static", [(700, "BarlowCondensed-Bold.ttf"), (900, "BarlowCondensed-Black.ttf")])),
    ("nunito", "Nunito", "rounded", "ofl/nunito", "OFL.txt", ("var", "Nunito[wght].ttf", [800, 900], {})),
    ("fredoka", "Fredoka", "rounded", "ofl/fredoka", "OFL.txt", ("var", "Fredoka[wdth,wght].ttf", [600, 700], {"wdth": 100})),
    ("baloo_2", "Baloo 2", "rounded", "ofl/baloo2", "OFL.txt", ("var", "Baloo2[wght].ttf", [800], {})),
    # Playfair Display left out: its OFL reserves the name "Playfair Display" and Google ships it variable-only, so a static
    # instance would be a Modified Version that may not keep the name. Instrument Serif (static upstream, no RFN) instead.
    ("instrument_serif", "Instrument Serif", "serif", "ofl/instrumentserif", "OFL.txt", ("static", [(400, "InstrumentSerif-Regular.ttf")])),
    ("dm_serif_display", "DM Serif Display", "serif", "ofl/dmserifdisplay", "OFL.txt", ("static", [(400, "DMSerifDisplay-Regular.ttf")])),
    ("fraunces", "Fraunces", "serif", "ofl/fraunces", "OFL.txt", ("var", "Fraunces[SOFT,WONK,opsz,wght].ttf", [700, 900], {"opsz": 72, "SOFT": 0, "WONK": 0})),
    ("permanent_marker", "Permanent Marker", "handwritten", "apache/permanentmarker", "LICENSE.txt", ("static", [(400, "PermanentMarker-Regular.ttf")])),
    ("caveat_brush", "Caveat Brush", "handwritten", "ofl/caveatbrush", "OFL.txt", ("static", [(400, "CaveatBrush-Regular.ttf")])),
    ("kalam", "Kalam", "handwritten", "ofl/kalam", "OFL.txt", ("static", [(700, "Kalam-Bold.ttf")])),
    ("bangers", "Bangers", "comic", "ofl/bangers", "OFL.txt", ("static", [(400, "Bangers-Regular.ttf")])),
    ("luckiest_guy", "Luckiest Guy", "comic", "apache/luckiestguy", "LICENSE.txt", ("static", [(400, "LuckiestGuy-Regular.ttf")])),
    ("jetbrains_mono", "JetBrains Mono", "mono", "ofl/jetbrainsmono", "OFL.txt", ("var", "JetBrainsMono[wght].ttf", [700, 800], {})),
]


def get(url, path):
    if not os.path.exists(path):
        urllib.request.urlretrieve(url, path)
    return path


def sha(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()


def name(f, i):
    r = f["name"].getName(i, 3, 1, 0x409) or f["name"].getName(i, 1, 0, 0)
    return str(r) if r else None


def set_names(f, fam, w):
    """Static naming for one weight: RIBBI Bold -> family + 'Bold'; any other weight -> '<family> <Weight>' + 'Regular'
    (Google static convention), typographic family/subfamily 16/17, full name, postscript name; Windows records only."""
    wn = WN[w]; nt = f["name"]
    nt.names = [n for n in nt.names if n.platformID == 3 and n.nameID not in (1, 2, 4, 6, 16, 17, 25)]
    if w == 700: n1, n2 = fam, "Bold"
    elif w == 400: n1, n2 = fam, "Regular"
    else: n1, n2 = f"{fam} {wn}", "Regular"
    full = fam if w == 400 else f"{fam} {wn}"
    ps = re.sub(r"[^A-Za-z0-9]", "", fam) + "-" + wn
    for i, v in ((1, n1), (2, n2), (4, full), (6, ps), (16, fam), (17, wn)): nt.setName(v, i, 3, 1, 0x409)
    nt.setName(f"{fam} {wn} (static instance made with fontTools for ucl)", 3, 3, 1, 0x409)
    os2 = f["OS/2"]; os2.usWeightClass = w
    sel = os2.fsSelection & ~((1 << 0) | (1 << 5) | (1 << 6))
    os2.fsSelection = sel | ((1 << 5) if w == 700 else (1 << 6))
    f["head"].macStyle = (f["head"].macStyle & ~1) | (1 if w == 700 else 0)


def rfn(txt):
    m = re.search(r"Reserved Font Name[s]?\s*[\"'“]?([^\n\"'”]+)", txt)
    return m.group(1).strip() if m else None


entries = []
for pid, fam, cat, gdir, lic, spec in LIB:
    licp = os.path.join(LD, f"{pid}-{lic}")
    get(GF + f"{gdir}/{lic}", licp)
    ltxt = open(licp, encoding="utf-8", errors="replace").read()
    licence = "Apache-2.0" if lic.startswith("LICENSE") else "OFL-1.1"
    if spec[0] == "static":
        for w, src in spec[1]:
            if src is None:   # existing vendored file (Montserrat Bold)
                out = os.path.join(FD, "Montserrat-Bold.ttf"); url = MS + "Montserrat-Bold.ttf"; how = "upstream static (already vendored)"
            else:
                url = src if src.startswith("http") else GF + f"{gdir}/{src}"
                out = os.path.join(FD, os.path.basename(url)); get(url, out); how = "upstream static"
            f = TTFont(out); entries.append(dict(pid=pid, fam=fam, cat=cat, w=w, file=os.path.basename(out), url=url, lic=licence, licfile=os.path.basename(licp),
                                                 how=how, n1=name(f, 1), os2w=f["OS/2"].usWeightClass, rfn=rfn(ltxt)))
    else:
        vf_name, weights, pins = spec[1], spec[2], spec[3]
        vf = get(GF + f"{gdir}/{urllib.request.quote(vf_name)}", os.path.join(DL, vf_name))
        for w in weights:
            f = TTFont(vf); axes = {a.axisTag: (a.minValue, a.maxValue) for a in f["fvar"].axes}
            loc = {a: (pins[a] if a in pins else (w if a == "wght" else None)) for a in axes}
            loc = {a: v for a, v in loc.items() if v is not None}
            for a in axes:
                if a not in loc: loc[a] = [x for x in f["fvar"].axes if x.axisTag == a][0].defaultValue
            assert axes["wght"][0] <= w <= axes["wght"][1], (fam, w, axes)
            st = instancer.instantiateVariableFont(f, loc, updateFontNames=False)
            for t in ("STAT", "MVAR", "HVAR", "VVAR", "avar", "gvar", "fvar", "cvar"):
                if t in st: del st[t]
            set_names(st, fam, w)
            fn = re.sub(r"[^A-Za-z0-9]", "", fam) + "-" + WN[w] + ".ttf"
            out = os.path.join(FD, fn); st.save(out)
            entries.append(dict(pid=pid, fam=fam, cat=cat, w=w, file=fn, url=GF + f"{gdir}/{vf_name}", lic=licence, licfile=os.path.basename(licp),
                                how=f"static instance of the variable font ({', '.join(f'{k}={v:g}' for k, v in sorted(loc.items()))}) made with fontTools {__import__('fontTools').version}",
                                n1=name(TTFont(out), 1), os2w=TTFont(out)["OS/2"].usWeightClass, rfn=rfn(ltxt)))

json.dump(entries, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "font_entries.json"), "w"), indent=1)
tot = sum(os.path.getsize(os.path.join(FD, e["file"])) for e in entries)
for e in entries: print(f"{e['pid']:22s} {e['w']} {e['file']:38s} n1={e['n1']!r:32s} os2={e['os2w']} {os.path.getsize(os.path.join(FD, e['file']))//1024}KB rfn={e['rfn']}")
print("files", len(entries), "MB", round(tot / 1e6, 2))
