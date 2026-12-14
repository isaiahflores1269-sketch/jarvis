"""
JARVIS LARGO - Vídeos largos (5-9 min, 16:9) de curiosidades, 100% GitHub Actions.
1) Gemini: esquema + capítulos + revisión de datos  2) Edge-TTS por capítulo + clips horizontales de Pexels
3) FFmpeg: subtítulos, música, miniatura  4) YouTube: se sube PRIVADO con publishAt (queda PROGRAMADO)

Guarda su memoria en archivos propios (largos.json, temas_largos.json, clips_largos.json, estado_largos.json)
para no chocar con los Shorts. Mantiene un colchón de BUFFER_DIAS vídeos ya programados por delante.
Secrets: GEMINI_API_KEY, PEXELS_API_KEY, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
"""
import asyncio, json, os, pathlib, random, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import jarvis
import render

W, H = 1920, 1080
TMP = pathlib.Path("tmp_largo"); TMP.mkdir(exist_ok=True)
LARGOS = pathlib.Path("largos.json")
TEMAS_L = pathlib.Path("temas_largos.json")
CLIPS_L = pathlib.Path("clips_largos.json")
ESTADO = pathlib.Path("estado_largos.json")
BUFFER_DIAS = int(os.getenv("BUFFER_DIAS", "3"))
HORA_PUBLICACION = int(os.getenv("HORA_LARGO", "17"))  # hora de España
TZ = ZoneInfo("Europe/Madrid")
PEXELS_KEY = os.getenv("PEXELS_API_KEY", "")
PIXABAY_KEY = os.getenv("PIXABAY_API_KEY", "")
FONT = os.getenv("JARVIS_FONT", "Montserrat Black")
RATE = os.getenv("JARVIS_RATE_LARGO", "+5%")
N_CAP = int(os.getenv("CAPITULOS", "8"))
MIN_SEG, MAX_SEG = 360, 900  # duración válida del vídeo (segundos): 6-15 min (mínimo 5 para mid-roll)

FORMATOS = [
    "ranking: «Los 8 ... más ...» (cada capítulo es un elemento del ranking, de menos a más impactante)",
    "explicación a fondo: cómo funciona algo que todo el mundo usa o ve y casi nadie entiende",
    "mitos desmontados: 7 cosas que te enseñaron mal sobre un tema (cada capítulo desmonta una)",
    "misterios y rarezas: lo más raro que la ciencia todavía no ha explicado del todo (solo hechos conocidos)",
    "viaje por un tema: del origen a hoy, en capítulos con giros sorprendentes",
]


def _leer(p, defecto):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return defecto


def _guardar(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")


def estado(**kw):
    e = _leer(ESTADO, {})
    e.update(kw, actualizado=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    _guardar(ESTADO, e)


def sh(cmd, **kw):
    print(">", " ".join(str(c) for c in cmd[:7]), "...")
    return subprocess.run([str(c) for c in cmd], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)


# ---------------------------------------------------------------- COLCHÓN / PROGRAMACIÓN
def futuros():
    ahora = datetime.now(timezone.utc)
    out = []
    for v in _leer(LARGOS, []):
        try:
            t = datetime.fromisoformat(v["publicar"])
            if t > ahora:
                out.append(t)
        except Exception:
            pass
    return sorted(out)


def siguiente_hueco():
    """Primer día libre a las HORA_PUBLICACION (hora de España), siempre en el futuro."""
    ocupados = {t.astimezone(TZ).date() for t in futuros()}
    ahora = datetime.now(TZ)
    dia = ahora.date()
    cand = datetime(dia.year, dia.month, dia.day, HORA_PUBLICACION, 0, tzinfo=TZ)
    if cand < ahora + timedelta(hours=2):
        cand += timedelta(days=1)
    while cand.date() in ocupados:
        cand += timedelta(days=1)
    return cand.astimezone(timezone.utc)


# ---------------------------------------------------------------- GUION
def _repetido(titulo):
    usados = list(_leer(TEMAS_L, [])) + list(_leer(jarvis.TEMAS, []))
    if jarvis.STATS.exists():
        usados += [v["titulo"] for v in _leer(jarvis.STATS, [])]
    nuevo = jarvis._palabras(titulo)
    for u in usados:
        if len(nuevo & jarvis._palabras(u)) >= 2:
            return u
    try:
        r = jarvis.llm(f"""¿El vídeo "{titulo}" trata el MISMO tema central que alguno de estos ya publicados?
Cuenta como repetido si el tema central es el mismo aunque cambien las palabras.
Publicados: {json.dumps(usados[-120:], ensure_ascii=False)}
Devuelve SOLO JSON: {{"repetido": true/false, "cual": "título publicado o vacío"}}""", jarvis.REVISOR)
        if r.get("repetido"):
            return r.get("cual") or "repetido"
    except Exception as e:
        print("  comprobación de tema falló:", str(e)[:120])
    return None


def esquema(evitar):
    formato = random.choice(FORMATOS)
    cat = random.choice(jarvis.VARIANTES["categoria"])
    usados = list(_leer(TEMAS_L, []))[-40:] + list(_leer(jarvis.TEMAS, []))[-60:]
    prompt = f"""Eres JARVIS, guionista de un canal de YouTube en español de España de curiosidades y datos sorprendentes.
Planifica UN vídeo LARGO (6-8 minutos) con este formato: {formato}. Categoría: {cat}.
Devuelve SOLO un JSON con:
- titulo: 45-70 caracteres, sin emojis ni hashtags, con hueco de curiosidad concreto y SIN exagerar (debe coincidir con el contenido).
- texto_miniatura: 2-4 palabras MUY potentes y distintas del título.
- descripcion: 2-3 frases que resuman el vídeo (sin enlaces).
- hashtags: array de 4 (incluye "#curiosidades").
- capitulos: array de EXACTAMENTE {N_CAP} objetos {{"titulo": 3-7 palabras, "resumen": 1 frase con el contenido, "keywords": array de 3 palabras EN INGLÉS muy visuales para buscar vídeos de stock horizontales}}.
  El capítulo 1 es el GANCHO/introducción (promete lo que verá el espectador y abre un bucle de curiosidad) y el último es el cierre (conclusión + pregunta para comentar + «Suscríbete para más curiosidades.»).
REGLA DE ORO: SOLO datos muy conocidos y comprobables en cualquier enciclopedia. Nada de cifras discutibles ni mitos populares.
Temas ya usados (NO repetir ni parecidos): {' | '.join(usados + list(evitar)) or 'ninguno'}"""
    d = jarvis.llm(prompt, jarvis.ESCRITOR)
    caps = d.get("capitulos") or []
    if len(caps) < 6 or not all(k in d for k in ("titulo", "texto_miniatura", "descripcion", "hashtags")):
        raise RuntimeError("Esquema incompleto")
    d["capitulos"] = caps[:N_CAP]
    d["categoria"], d["formato"] = cat, formato.split(":")[0]
    return d


def escribir_capitulos(d):
    previo = ""
    n = len(d["capitulos"])
    for i, c in enumerate(d["capitulos"]):
        rol = ("Es el GANCHO: primera frase de máx. 10 palabras, en 2ª persona, que obligue a seguir viendo; no saludes ni digas «hoy vamos a»."
               if i == 0 else
               "Es el CIERRE: escribe 90-120 palabras (4-6 frases): recuerda lo más sorprendente del vídeo, deja una reflexión final, haz UNA pregunta concreta para comentar y termina EXACTAMENTE con la frase «Suscríbete para más curiosidades.»"
               if i == n - 1 else
               "Desarrolla este punto con un dato concreto, un giro o ejemplo sorprendente y una frase puente hacia el siguiente.")
        prompt = f"""Estás escribiendo el capítulo {i+1} de {n} de un vídeo largo de curiosidades en español de España.
VÍDEO: {d['titulo']}
ESQUEMA: {json.dumps([(x['titulo'], x['resumen']) for x in d['capitulos']], ensure_ascii=False)}
CAPÍTULO {i+1}: «{c['titulo']}» — {c['resumen']}
{rol}
Escribe 130-165 palabras (90-120 si es el cierre) para leer en voz alta, tono cercano y entretenido, frases de 6-16 palabras, sin listas, sin títulos, sin emojis, sin decir «capítulo».
REGLA DE ORO: solo datos muy conocidos y comprobables; si dudas de un dato, no lo pongas.
{('Lo ya dicho (no lo repitas): ' + previo[-900:]) if previo else ''}
Devuelve SOLO JSON: {{"guion": "..."}}"""
        minimo = 35 if i == n - 1 else 90  # el cierre puede ser más corto
        t = ""
        for intento in range(3):
            t = jarvis.llm(prompt, jarvis.ESCRITOR).get("guion", "").strip()
            if len(t.split()) >= minimo:
                break
            print(f"  capítulo {i+1} corto ({len(t.split())} palabras), reintento {intento+1}")
        else:
            raise RuntimeError(f"Capítulo {i+1} demasiado corto ({len(t.split())} palabras)")
        c["guion"] = t
        previo += " " + t


def revisar(d):
    texto = "\n\n".join(f"[{i+1}] {c['titulo']}\n{c['guion']}" for i, c in enumerate(d["capitulos"]))
    prompt = f"""Eres el editor jefe de un canal de curiosidades. Revisa este vídeo largo.
TÍTULO: {d['titulo']}
{texto}

Puntúa 1-10: veracidad (10 = todo son hechos conocidos y correctos), ritmo, titulo_coherente (¿el contenido cumple lo que promete el título?).
En datos_dudosos lista SOLO afirmaciones falsas o claramente exageradas, cada una como {{"capitulo": número, "dato": "texto"}}.
Devuelve SOLO JSON: veracidad, ritmo, titulo_coherente, datos_dudosos (lista), problemas (lista corta)."""
    return jarvis.llm(prompt, jarvis.REVISOR)


def corregir(d, rv):
    por_cap = {}
    for x in rv.get("datos_dudosos") or []:
        try:
            por_cap.setdefault(int(x.get("capitulo")), []).append(x.get("dato"))
        except Exception:
            pass
    for num, datos in por_cap.items():
        if not 1 <= num <= len(d["capitulos"]):
            continue
        c = d["capitulos"][num - 1]
        prompt = f"""Reescribe este capítulo de un vídeo de curiosidades ELIMINANDO por completo los datos dudosos (no los reformules; sustitúyelos por hechos muy conocidos y seguros del mismo punto).
CAPÍTULO: {c['titulo']}
DATOS DUDOSOS: {datos}
TEXTO: {c['guion']}
Mantén 130-165 palabras y el mismo tono y la misma frase final si la tenía. Devuelve SOLO JSON: {{"guion": "..."}}"""
        nuevo = jarvis.llm(prompt, jarvis.ESCRITOR).get("guion", "").strip()
        if len(nuevo.split()) >= (35 if num == len(d["capitulos"]) else 90):
            c["guion"] = nuevo


def preparar():
    descartados = []
    for intento in range(3):
        d = esquema(descartados)
        print(f"TEMA {intento+1}:", d["titulo"])
        rep = _repetido(d["titulo"])
        if rep:
            print("  descartado, repetido ->", rep); descartados += [d["titulo"], rep]; continue
        escribir_capitulos(d)
        for ronda in range(3):
            rv = revisar(d)
            ver = jarvis._num(rv.get("veracidad"))
            dud = rv.get("datos_dudosos") or []
            print(f"  revisión {ronda+1}: veracidad={ver} ritmo={rv.get('ritmo')} coherente={rv.get('titulo_coherente')} dudosos={dud}")
            coh = jarvis._num(rv.get("titulo_coherente")) >= 7
            if coh and ((ver >= 8 and not dud) or (ronda == 2 and ver >= 9 and len(dud) <= 1)):
                d["revision"] = {k: rv.get(k) for k in ("veracidad", "ritmo", "titulo_coherente")}
                return d
            if ronda < 2:
                corregir(d, rv)
        descartados.append(d["titulo"])
    raise RuntimeError("Ningún guion largo con datos fiables: no se publica")


# ---------------------------------------------------------------- VOZ
async def _tts(text, mp3, voice):
    render.RATE = RATE
    return await asyncio.wait_for(render.tts(text, mp3, voice), 240)


def voz(d):
    """Una locución por capítulo (así los tiempos de cada capítulo son exactos)."""
    voice = d.get("voz") or random.choice(["es-ES-AlvaroNeural", "es-ES-ElviraNeural"])
    palabras, inicios, wavs, t0 = [], [], [], 0.0
    for i, c in enumerate(d["capitulos"]):
        mp3, wav = TMP / f"cap{i}.mp3", TMP / f"cap{i}.wav"
        for intento in range(4):
            try:
                words = asyncio.run(_tts(c["guion"], mp3, voice)); break
            except Exception as e:
                print("  TTS falló:", str(e)[:120]); time.sleep(8 * (intento + 1))
        else:
            raise RuntimeError(f"TTS capítulo {i+1} falló")
        pausa = 0.55
        sh(["ffmpeg", "-y", "-i", mp3, "-af", f"apad=pad_dur={pausa}", "-ar", "44100", "-ac", "1", wav])
        dur_c = render.dur(wav)
        inicios.append(t0)
        palabras += [(a + t0, b + t0, w) for a, b, w in words]
        wavs.append(wav)
        t0 += dur_c
    lst = TMP / "voz.txt"
    lst.write_text("".join(f"file '{w.resolve()}'\n" for w in wavs))
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c:a", "aac", "-b:a", "160k", TMP / "voz.m4a"])
    return TMP / "voz.m4a", palabras, inicios, t0, voice


# ---------------------------------------------------------------- CLIPS
def clips_pixabay(c, necesarios, usados):
    """Clips horizontales de Pixabay (alternativa si no hay clave de Pexels)."""
    got = []
    kws = list(c.get("keywords", []))[:3] + [w for w in re.findall(r"[a-záéíóúñ]+", c["titulo"].lower()) if len(w) > 5][:1]
    for kw in kws + ["nature", "science", "city"]:
        if len(got) >= necesarios:
            break
        try:
            r = requests.get("https://pixabay.com/api/videos/", timeout=30,
                             params={"key": PIXABAY_KEY, "q": kw, "per_page": 20, "safesearch": "true"})
            hits = r.json().get("hits", [])
        except Exception as e:
            print("  pixabay error", str(e)[:100]); continue
        random.shuffle(hits)
        for h in hits:
            if len(got) >= necesarios:
                break
            if f"px{h['id']}" in usados:
                continue
            v = h["videos"].get("large") or {}
            if not v.get("url") or v.get("width", 0) <= v.get("height", 1):
                v = h["videos"].get("medium") or {}
            if not v.get("url") or v.get("width", 0) <= v.get("height", 1):
                continue
            p = TMP / f"c{len(usados)}_{len(got)}_{random.randint(0, 9999)}.mp4"
            try:
                p.write_bytes(requests.get(v["url"], timeout=120).content)
            except Exception as e:
                print("  descarga falló", str(e)[:100]); continue
            usados.add(f"px{h['id']}"); got.append(p)
    return got


def clips_capitulo(c, necesarios, usados):
    """Descarga clips horizontales de Pexels para un capítulo."""
    if not PEXELS_KEY:
        return clips_pixabay(c, necesarios, usados)
    got = []
    kws = list(c.get("keywords", []))[:3] + [w for w in re.findall(r"[a-záéíóúñ]+", c["titulo"].lower()) if len(w) > 5][:1]
    for kw in kws + ["nature", "science", "city"]:
        if len(got) >= necesarios:
            break
        try:
            r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": PEXELS_KEY}, timeout=30,
                             params={"query": kw, "orientation": "landscape", "per_page": 12})
            vids = r.json().get("videos", [])
        except Exception as e:
            print("  pexels error", str(e)[:100]); continue
        random.shuffle(vids)
        for v in vids:
            if len(got) >= necesarios:
                break
            if f"pe{v['id']}" in usados:
                continue
            files = [f for f in v["video_files"] if f.get("height") and 720 <= f["height"] <= 1440 and f.get("width", 0) > f["height"]]
            if not files:
                continue
            f = min(files, key=lambda x: abs(x["height"] - 1080))
            p = TMP / f"c{len(usados)}_{len(got)}_{random.randint(0, 9999)}.mp4"
            try:
                p.write_bytes(requests.get(f["link"], timeout=120).content)
            except Exception as e:
                print("  descarga falló", str(e)[:100]); continue
            usados.add(f"pe{v['id']}"); got.append(p)
    return got


def fondo(d, inicios, total, out):
    if not PEXELS_KEY and not PIXABAY_KEY:
        raise RuntimeError("Falta PEXELS_API_KEY o PIXABAY_API_KEY")
    usados = set(_leer(CLIPS_L, []))
    segs, huecos = [], 0
    for i, c in enumerate(d["capitulos"]):
        ini = inicios[i]
        fin = inicios[i + 1] if i + 1 < len(inicios) else total
        dc = fin - ini
        n = max(2, round(dc / 9))
        clips = clips_capitulo(c, n, usados)
        if not clips:
            huecos += 1
            sh(["ffmpeg", "-y", "-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0=0x0f2027:c1=0x2c5364:speed=0.02:d={dc:.2f}",
                "-t", f"{dc:.2f}", "-r", "30", "-pix_fmt", "yuv420p", TMP / f"s{i}_0.mp4"])
            segs.append(TMP / f"s{i}_0.mp4"); continue
        seg = dc / len(clips)
        for j, cl in enumerate(clips):
            p = TMP / f"s{i}_{j}.mp4"
            dc_clip = render.dur(cl)
            ss = random.uniform(0, max(dc_clip - seg - 0.5, 0)) if dc_clip > seg + 1 else 0
            sh(["ffmpeg", "-y", "-ss", f"{ss:.2f}", "-stream_loop", "-1", "-i", cl, "-t", f"{seg:.3f}", "-an",
                "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", p])
            segs.append(p)
    if huecos > len(d["capitulos"]) // 3:
        raise RuntimeError(f"Demasiados capítulos sin clips ({huecos})")
    _guardar(CLIPS_L, list(usados)[-900:])
    lst = TMP / "bg.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])


# ---------------------------------------------------------------- SUBTÍTULOS
def ass(palabras, d, inicios, total, path):
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{FONT},58,&H00FFFFFF,&H000000FF,&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,5,2,2,160,160,70,1
Style: Cap,{FONT},50,&H00000000,&H000000FF,&H0000E5FF,&H0000E5FF,0,0,0,0,100,100,0,0,3,16,0,7,60,60,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lineas, g = [], []

    def vol(g):
        txt = render._limpia(" ".join(w[2] for w in g))
        lineas.append(f"Dialogue: 0,{render.ts(g[0][0])},{render.ts(min(g[-1][1] + 0.25, total))},Main,,0,0,0,,{txt}")

    for w in palabras:
        g.append(w)
        largo = len(" ".join(x[2] for x in g))
        if len(g) >= 4 and (re.search(r"[.?!:;]$", w[2]) or largo > 38 or (len(g) >= 6 and re.search(r",$", w[2]))):
            vol(g); g = []
    if g:
        vol(g)
    for i, c in enumerate(d["capitulos"]):
        if 0 < i < len(d["capitulos"]) - 1:
            lineas.append(f"Dialogue: 1,{render.ts(inicios[i] + 0.2)},{render.ts(inicios[i] + 3.4)},Cap,,0,0,0,,{{\\fad(150,250)}}{i}. {render._limpia(c['titulo']).upper()}")
    pathlib.Path(path).write_text(cab + "\n".join(lineas), "utf-8")


# ---------------------------------------------------------------- MONTAJE
def montar(d, out="largo.mp4"):
    vm4a, palabras, inicios, total_voz, voice = voz(d)
    d["voz"] = voice
    total = total_voz + 0.8
    print(f"VOZ OK: {total:.0f}s, {len(palabras)} palabras, {len(inicios)} capítulos")
    if not MIN_SEG <= total <= MAX_SEG:
        raise RuntimeError(f"Duración fuera de rango: {total:.0f}s")
    bg = TMP / "bg.mp4"
    fondo(d, inicios, total, bg)
    sub = TMP / "subs.ass"
    ass(palabras, d, inicios, total, sub)
    render.make_music(90.0, TMP / "musica.wav")
    render.make_sfx(inicios, total, TMP / "sfx.wav")
    mix = (f"[1:a]aresample=44100,aformat=channel_layouts=stereo,volume=1.15,asplit=2[voz][key];"
           f"[2:a]volume={os.getenv('JARVIS_MUSIC_VOL', '0.13')}[mus];[mus][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350[musd];"
           f"[3:a]volume=0.8[fx];[voz][musd][fx]amix=inputs=3:normalize=0:duration=first,afade=t=out:st={total-1.5:.2f}:d=1.5,alimiter=limit=0.95[a]")
    sh(["ffmpeg", "-y", "-i", bg, "-i", vm4a, "-stream_loop", "-1", "-i", TMP / "musica.wav", "-i", TMP / "sfx.wav",
        "-filter_complex", f"[0:v]eq=brightness=-0.05:saturation=1.1,ass={sub}[v];{mix}",
        "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out])
    miniatura(d, bg)
    return total, inicios


def miniatura(d, bg):
    base = TMP / "base.jpg"
    sh(["ffmpeg", "-y", "-ss", "4", "-i", bg, "-frames:v", "1", "-vf", "scale=1280:720", "-q:v", "2", base])
    txt = TMP / "mini.txt"
    palabras = render._limpia(d.get("texto_miniatura", "")).upper().split()
    mitad = (len(palabras) + 1) // 2 if len(palabras) > 2 else len(palabras)
    txt.write_text(" ".join(palabras[:mitad]) + ("\n" + " ".join(palabras[mitad:]) if palabras[mitad:] else ""), "utf-8")
    try:
        sh(["ffmpeg", "-y", "-i", base, "-vf",
            f"eq=brightness=-0.12,drawtext=font='{FONT}':textfile={txt}:fontsize=120:fontcolor=0xFFE500:borderw=9:bordercolor=black:"
            f"box=1:boxcolor=black@0.45:boxborderw=28:x=(w-text_w)/2:y=(h-text_h)/2:line_spacing=12",
            "-frames:v", "1", "-q:v", "2", "thumb_largo.jpg"])
    except Exception as e:
        print("  miniatura con texto falló, uso fotograma:", str(e)[:150])
        (pathlib.Path("thumb_largo.jpg")).write_bytes(base.read_bytes())


def control(path, total):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,width,height",
                        "-of", "json", path], capture_output=True, text=True)
    meta = json.loads(p.stdout)
    dur = float(meta["format"]["duration"]); size = int(meta["format"]["size"])
    v = next((s for s in meta["streams"] if s["codec_type"] == "video"), {})
    probs = []
    if (v.get("width"), v.get("height")) != (W, H):
        probs.append(f"resolución {v.get('width')}x{v.get('height')}")
    if abs(dur - total) > 5:
        probs.append(f"duración {dur:.0f}s vs {total:.0f}s esperados")
    if size < 15_000_000:
        probs.append(f"archivo pequeño ({size/1e6:.1f} MB)")
    if size > 900_000_000:
        probs.append("archivo demasiado grande")
    bd = subprocess.run(["ffmpeg", "-i", path, "-vf", "blackdetect=d=1:pix_th=0.10", "-an", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    negro = sum(float(x) for x in re.findall(r"black_duration:([\d.]+)", bd))
    if negro / max(dur, 1) > 0.1:
        probs.append(f"{negro:.0f}s en negro")
    return probs


# ---------------------------------------------------------------- YOUTUBE
def fmt_t(s):
    s = int(s)
    return f"{s//60}:{s%60:02d}"


def subir(path, d, inicios, publicar_utc):
    h = jarvis.yt_headers()
    caps = "\n".join(f"{fmt_t(t)} {('Introducción' if i == 0 else c['titulo'])}" for i, (t, c) in enumerate(zip(inicios, d["capitulos"])))
    desc = f"{d['descripcion']}\n\nCapítulos:\n{caps}\n\nSuscríbete para una curiosidad nueva cada día 🔔\n\n{' '.join(d['hashtags'])}"
    meta = {"snippet": {"title": d["titulo"][:100], "description": desc[:4900],
                        "tags": [t.lstrip('#') for t in d["hashtags"]] + ["curiosidades", "datos curiosos"],
                        "categoryId": "27", "defaultLanguage": "es", "defaultAudioLanguage": "es"},
            "status": {"privacyStatus": "private", "publishAt": publicar_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                       "selfDeclaredMadeForKids": False}}
    init = requests.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                         headers={**h, "Content-Type": "application/json", "X-Upload-Content-Type": "video/mp4"}, json=meta, timeout=60)
    init.raise_for_status()
    up = requests.put(init.headers["Location"], headers={**h, "Content-Type": "video/mp4"}, data=open(path, "rb"), timeout=1800)
    up.raise_for_status()
    vid = up.json()["id"]
    print(f"SUBIDO (programado {publicar_utc.astimezone(TZ):%d/%m %H:%M}) -> https://youtu.be/{vid}")
    if os.path.exists("thumb_largo.jpg"):
        t = requests.post(f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}",
                          headers={**h, "Content-Type": "image/jpeg"}, data=open("thumb_largo.jpg", "rb"), timeout=60)
        print("MINIATURA ->", "ok" if t.ok else f"no aplicada ({t.status_code}: {t.text[:120]})")
    return vid


# ---------------------------------------------------------------- MAIN
def main():
    fut = futuros()
    print(f"Largos programados por delante: {len(fut)} (colchón objetivo {BUFFER_DIAS})")
    if len(fut) >= BUFFER_DIAS and os.getenv("FORZAR") != "1":
        estado(ok=True, nota=f"Colchón lleno ({len(fut)} programados)", programados=len(fut))
        print("Colchón lleno: nada que generar."); return
    try:
        d = preparar()
    except RuntimeError as e:
        if "Ninguna IA" not in str(e):
            raise
        print("IA saturada: espero 4 min y reintento..."); time.sleep(240); d = preparar()
    print("GUION APROBADO:", d["titulo"])
    total, inicios = montar(d)
    probs = control("largo.mp4", total)
    if probs:
        raise SystemExit(f"NO SE PUBLICA: control de calidad -> {probs}")
    TEMAS_L.write_text(json.dumps((_leer(TEMAS_L, []) + [d["titulo"]])[-150:], ensure_ascii=False, indent=1), "utf-8")
    publicar = siguiente_hueco()
    vid = subir("largo.mp4", d, inicios, publicar)
    largos = _leer(LARGOS, [])
    largos.append({"id": vid, "titulo": d["titulo"], "publicar": publicar.isoformat(), "duracion": round(total),
                   "fecha_creado": time.strftime("%Y-%m-%d %H:%M"), "formato": d.get("formato"), "categoria": d.get("categoria"),
                   "revision": d.get("revision")})
    _guardar(LARGOS, largos[-300:])
    estado(ok=True, nota=f"Subido y programado: {d['titulo']}", programados=len(futuros()), ultimo_largo=vid)


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:
        estado(ok=False, nota=f"Error: {str(e)[:300]}")
        raise
