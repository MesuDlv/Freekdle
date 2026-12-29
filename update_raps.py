#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Actualizador automático de catálogo de raps de YouTube para Tic-Tac-Toe.

Características:
- Resuelve URLs /channel/UC..., /@handle (incluyendo puntos finales) y /user/...
- Cachea channel_id y uploads_playlist_id para ahorrar cuota de YouTube Data API v3.
- Filtra directos (live/upcoming y streams largos), shorts y videos que no son raps/canciones.
- Clasifica cada rap en etiquetas para Tic-Tac-Toe: medio (anime/videojuego/etc.),
  franquicia (bluelock, naruto, etc.), duración, año, colaboración/cypher/batalla y grupo.
- Genera:
  * data/raps.json          (base de datos estructurada para apps / Tic-Tac-Toe)
  * data/raps_catalogo.md   (vista legible por grupo y canal)
  * data/descartados.json   (auditoría de videos descartados con motivo)
  * data/state.json         (caché de canales y último escaneo)
- Soporta excepciones manuales en manual_overrides.json (exclude_ids, include_ids, tag_overrides).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

try:
    import requests
except ImportError:
    print(
        "ERROR: falta la librería 'requests'. Instálala con: pip install -r requirements.txt",
        file=sys.stderr,
    )
    sys.exit(1)

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"

# Configuración de filtrado
SHORTS_MAX_SECONDS = 65          # YouTube Shorts clásicos (<=60s) + pequeño margen
MAX_SONG_DURATION_SECONDS = 1800 # 30 min: evita VODs de directos largos que no sean cyphers
RECENT_SCAN_LIMIT = 50           # En modo incremental diario, revisa últimos N videos por canal

BASE_DIR = Path(__file__).resolve().parent
CHANNELS_FILE = BASE_DIR / "channels.json"
OVERRIDES_FILE = BASE_DIR / "manual_overrides.json"
DATA_DIR = BASE_DIR / "data"
RAPS_JSON_FILE = DATA_DIR / "raps.json"
CATALOG_MD_FILE = DATA_DIR / "raps_catalogo.md"
DISCARDED_JSON_FILE = DATA_DIR / "descartados.json"
STATE_JSON_FILE = DATA_DIR / "state.json"

# ---------------------------------------------------------------------------
# Reglas de filtrado (no-raps, directos, shorts)
# ---------------------------------------------------------------------------

EXCLUDE_PHRASES = [
    r"\badi[oó]s\b",
    r"\bgracias por\b",
    r"\bmuchas gracias\b",
    r"\bdespedida\b",
    r"\bmi retiro\b",
    r"\bcomunicado\b",
    r"\banuncio\b",
    r"\baviso\b",
    r"\bnoticias?\b",
    r"\bactualizaci[oó]n\b",
    r"\bespecial\s+(\d+|de\s+suscriptores|subs|q&a)\b",
    r"\bvlog\b",
    r"\bq\s*&\s*a\b",
    r"\bpreguntas\s+y\s+respuestas\b",
    r"\b50\s+cosas\b",
    r"\breacci[oó]n\b",
    r"\breaccionando\b",
    r"\breacting\b",
    r"\btier\s*list\b",
    r"\branking\b",
    r"\btop\s+\d+\b",
    r"\btr[aá]iler\b",
    r"\bteaser\b",
    r"\badelanto\b",
    r"\bpreview\b",
    r"\bmaking\s+of\b",
    r"\bdetr[aá]s\s+de\s+c[aá]maras\b",
    r"\binstrumental\b",
    r"\bkaraoke\b",
    r"\bacapella\b",
    r"\btutorial\b",
    r"\bgameplay\b",
    r"\bjugando\b",
    r"\bpodcast\b",
    r"\bentrevista\b",
    r"\bcharlando\b",
    r"\bhablando\s+(de|sobre)\b",
    r"\bexplicando\b",
    r"\banalizando\b",
    r"\bresumen\b",
    r"\bunboxing\b",
    r"\bsorteo\b",
    r"\bdirecto\b",
    r"\ben\s+vivo\b",
    r"\blivestream\b",
    r"\bstream\b",
    r"\breto\b",
    r"\bchallenge\b",
    r"\bbroma\b",
    r"\bcr[ií]tica\b",
    r"\bopini[oó]n\b",
    r"\btodos\s+mis\s+raps\b",
    r"\bcompilaci[oó]n\b",
    r"\brecopilatorio\b",
    r"\bplaylist\b",
    r"\bmarat[oó]n\b",
]

POSITIVE_SONG_PATTERNS = [
    r"\brap\b",
    r"\braps\b",
    r"\bcanci[oó]n\b",
    r"\bsong\b",
    r"\bcypher\b",
    r"\bbatalla\b",
    r"\bmecanismo\b",
    r"\bfreestyle\b",
    r"\bcover\b",
    r"\bparodia\b",
    r"\bremix\b",
    r"\btrap\b",
    r"\bdrill\b",
    r"\broc?k\b",
    r"\bbalada\b",
    r"\bac[uú]stic[oa]\b",
    r"\bsesi[oó]n\b",
    r"\bft\.?\b",
    r"\bfeat\.?\b",
    r"\bprod\.?\b",
    r"\bmusic\s+video\b",
    r"\bvideo\s+oficial\b",
    r"\bofficial\s+video\b",
    r"\blyric\s+video\b",
    r"\btema\b",
]

HARD_EXCLUDE_ALWAYS = [
    r"\bteaser\b",
    r"\badelanto\b",
    r"\bpreview\b",
    r"\btr[aá]iler\b",
    r"\binstrumental\b",
    r"\bkaraoke\b",
    r"\bacapella\b",
    r"\breacci[oó]n\b",
    r"\breaccionando\b",
    r"\bdirecto\b",
    r"\ben\s+vivo\b",
    r"\blivestream\b",
    r"\bcompilaci[oó]n\b",
    r"\brecopilatorio\b",
    r"\btodos\s+mis\s+raps\b",
    r"\bmarat[oó]n\b",
    r"\bplaylist\b",
    r"\bmaking\s+of\b",
    r"\bdetr[aá]s\s+de\s+c[aá]maras\b",
]

SHORTS_TAG_RE = re.compile(r"#shorts?\b", re.IGNORECASE)
EXCLUDE_RE = re.compile("|".join(EXCLUDE_PHRASES), re.IGNORECASE)
HARD_EXCLUDE_RE = re.compile("|".join(HARD_EXCLUDE_ALWAYS), re.IGNORECASE)
POSITIVE_RE = re.compile("|".join(POSITIVE_SONG_PATTERNS), re.IGNORECASE)

# ---------------------------------------------------------------------------
# Diccionario de clasificación para Tic-Tac-Toe
# Cada entrada: (slug_franquicia, medio, [patrones regex])
# ---------------------------------------------------------------------------

FRANCHISE_RULES: list[tuple[str, str, list[str]]] = [
    # Anime / Manga
    ("bluelock", "anime", [r"blue\s*lock", r"\bisagi\b", r"\bbachira\b", r"\bnagi\b", r"\bbarou\b", r"\bshidou\b", r"\bkaiser\b", r"\bsae\s+itoshi\b", r"\brin\s+itoshi\b"]),
    ("naruto", "anime", [r"\bnaruto\b", r"\bsasuke\b", r"\bitachi\b", r"\bmadara\b", r"\bobito\b", r"\bkakashi\b", r"\bminato\b", r"\bpain\b", r"\bakatsuki\b", r"\bjiraiya\b", r"\bhashirama\b", r"\bkurama\b", r"\bshisui\b", r"\bboruto\b"]),
    ("onepiece", "anime", [r"one\s*piece", r"\bluffy\b", r"\bzoro\b", r"\bsanji\b", r"\bshanks\b", r"\bkaido\b", r"\bkatakuri\b", r"\blaw\b", r"\bdoflamingo\b", r"\bbarbanegra\b", r"\bbarba\s*blanca\b", r"\broger\b", r"\bace\b", r"\bgear\s*5\b", r"\bnika\b"]),
    ("dragonball", "anime", [r"dragon\s*ball", r"\bgoku\b", r"\bvegeta\b", r"\bgohan\b", r"\bfreezer\b", r"\bbroly\b", r"\bjiren\b", r"\btrunks\b", r"\bbu+u\b", r"\bgogeta\b", r"\bvegito\b", r"\bblack\s+goku\b", r"\bcell\b"]),
    ("jujutsukaisen", "anime", [r"jujutsu\s*kaisen", r"\bjjk\b", r"\bgojo\b", r"\bsukuna\b", r"\byuji\b", r"\bitadori\b", r"\bmegumi\b", r"\byuta\b", r"\btoji\b", r"\bgeto\b", r"\bkenjaku\b", r"\bchoso\b", r"\bhakari\b", r"\bnanami\b", r"\bmahoraga\b", r"\bmahito\b"]),
    ("kimetsu", "anime", [r"kimetsu", r"demon\s*slayer", r"\btanjiro\b", r"\bzenitsu\b", r"\binosuke\b", r"\brengoku\b", r"\btengen\b", r"\bmuzan\b", r"\bakaza\b", r"\bkokushibo\b", r"\bdouma\b", r"\btomioka\b", r"\bmuichiro\b", r"\bshinobu\b", r"\byoriichi\b"]),
    ("shingeki", "anime", [r"shingeki", r"attack\s*on\s*titan", r"ataque\s+a\s+los\s+titanes", r"\beren\b", r"\blevi\b", r"\bmikasa\b", r"\barmin\b", r"\berwin\b", r"\breiner\b", r"\bzeke\b"]),
    ("myheroacademia", "anime", [r"my\s*hero\s*academia", r"boku\s*no\s*hero", r"\bmha\b", r"\bdeku\b", r"\bmidoriya\b", r"\bbakugo\b", r"\btodoroki\b", r"\ball\s*might\b", r"\bshigaraki\b", r"\bdabi\b", r"\bendeavor\b", r"\ball\s*for\s*one\b", r"\bhawks\b"]),
    ("chainsawman", "anime", [r"chainsaw\s*man", r"\bdenji\b", r"\bmakima\b", r"\baki\b", r"\bpower\b", r"\bpochita\b", r"\breze\b"]),
    ("sololeveling", "anime", [r"solo\s*leveling", r"\bjin\s*-?\s*woo\b", r"\bsung\s+jin\b", r"\bigris\b", r"\bberu\b"]),
    ("bleach", "anime", [r"\bbleach\b", r"\bichigo\b", r"\baizen\b", r"\byhwach\b", r"\bzaraki\b", r"\bkenpachi\b", r"\bbyakuya\b", r"\bulquiorra\b", r"\bgrimmjow\b", r"\byamamoto\b", r"\btoshiro\b", r"\bbankai\b"]),
    ("hunterxhunter", "anime", [r"hunter\s*x?\s*hunter", r"\bhxh\b", r"\bgon\b", r"\bkillua\b", r"\bhisoka\b", r"\bkurapika\b", r"\bmeruem\b", r"\bnetero\b", r"\bchrollo\b"]),
    ("tokyorevengers", "anime", [r"tokyo\s*revengers", r"\bmikey\b", r"\bdraken\b", r"\btakemichi\b", r"\bbaji\b", r"\bchifuyu\b", r"\bkisaki\b", r"\bsano\s+manjiro\b", r"\btoman\b"]),
    ("shuumatsu", "anime", [r"sh[uū]+matsu", r"tameemon", r"record\s*of\s*ragnarok", r"\bad[aá]n\b", r"\bzeus\b", r"\bposeid[oó]n\b", r"\bkojiro\b", r"\bjack\s+el\s+destripador\b", r"\bbuda\b", r"\bshiva\b", r"\bhades\b", r"\bqin\s+shi\b", r"\bbeelzebub\b", r"\btesla\b", r"\bleonidas\b", r"\bapolo\b", r"\bloki\b", r"\bsusanoo\b", r"\bokita\b"]),
    ("blackclover", "anime", [r"black\s*clover", r"\basta\b", r"\byuno\b", r"\byami\b", r"\bliebe\b", r"\bjulius\b", r"\blucius\b", r"\bnoelle\b"]),
    ("onepunchman", "anime", [r"one\s*punch\s*man", r"\bsaitama\b", r"\bgarou\b", r"\bgenos\b", r"\bboros\b"]),
    ("deathnote", "anime", [r"death\s*note", r"\blight\s+yagami\b", r"\bkira\b", r"\bryuk\b"]),
    ("jojo", "anime", [r"\bjojo\b", r"\bjotaro\b", r"\bdio\b", r"\bgiorno\b", r"\bjosuke\b", r"\bjolyne\b", r"\bpucci\b"]),
    ("berserk", "anime", [r"\bberserk\b", r"\bguts\b", r"\bgriffith\b"]),
    ("vinlandsaga", "anime", [r"vinland\s*saga", r"\bthorfinn\b", r"\baskeladd\b", r"\bthors\b", r"\bcanute\b"]),
    ("haikyuu", "anime", [r"haikyu+", r"haiky[uū]", r"\bhinata\b", r"\bkageyama\b", r"\boikawa\b", r"\bkarasuno\b"]),
    ("dandadan", "anime", [r"dan\s*da\s*dan", r"\bokarun\b", r"\bmomo\s+ayase\b"]),
    ("sakamotodays", "anime", [r"sakamoto\s*days", r"\bnagumo\b", r"\bshishiba\b"]),
    ("kagurabachi", "anime", [r"kagurabachi", r"\bchihiro\b"]),
    ("kaiju8", "anime", [r"kaiju\s*no\.?\s*8", r"kaiju\s*8", r"\bkafka\s+hibino\b"]),
    ("frieren", "anime", [r"\bfrieren\b", r"\bhimmel\b"]),
    ("evangelion", "anime", [r"evangelion", r"\bshinji\b", r"\basuka\b", r"\brei\s+ayanami\b"]),
    ("fate", "anime", [r"\bfate\b", r"\bgilgamesh\b", r"\bsaber\b", r"\bemiya\b"]),
    ("fullmetal", "anime", [r"fullmetal", r"\bfma\b", r"\bedward\s+elric\b", r"\broy\s+mustang\b"]),
    ("tokyoghoul", "anime", [r"tokyo\s*ghoul", r"\bkaneki\b"]),
    ("nanatsu", "anime", [r"nanatsu", r"siete\s+pecados", r"\bmeliodas\b", r"\bescanor\b", r"\bban\b"]),
    ("fairytail", "anime", [r"fairy\s*tail", r"\bnatsu\b", r"\bgray\s+fullbuster\b", r"\bzeref\b"]),
    ("mobpsycho", "anime", [r"mob\s*psycho", r"\bshigeo\b", r"\breigen\b"]),
    ("codegeass", "anime", [r"code\s*geass", r"\blelouch\b"]),
    ("sao", "anime", [r"sword\s*art\s*online", r"\bkirito\b"]),
    ("rezero", "anime", [r"re:\s*zero", r"\bsubaru\b", r"\brem\b"]),
    ("fireforce", "anime", [r"fire\s*force", r"\bshinra\b", r"\bsh[oō]\b", r"\barthur\b", r"\bbenimaru\b"]),
    ("souleater", "anime", [r"soul\s*eater", r"\bmaka\b"]),
    ("gintama", "anime", [r"\bgintama\b", r"\bgintoki\b"]),
    ("inazuma", "anime", [r"inazuma\s*eleven", r"\bmark\s+evans\b", r"\baxel\s+blaze\b"]),
    ("pokemon", "videojuego", [r"pok[eé]mon", r"\bash\s+ketchum\b", r"\bpikachu\b", r"\bmewtwo\b", r"\bcharizard\b"]),
    ("digimon", "anime", [r"\bdigimon\b"]),
    ("saintseiya", "anime", [r"saint\s*seiya", r"caballeros\s+del\s+zodiaco"]),
    ("yugioh", "anime", [r"yu-?gi-?oh", r"\byugi\b", r"\bkaiba\b"]),
    ("baki", "anime", [r"\bbaki\b", r"\byujiro\b"]),
    ("kengan", "anime", [r"\bkengan\b", r"\bohma\b"]),
    ("drstone", "anime", [r"dr\.?\s*stone", r"\bsenku\b"]),
    ("spyxfamily", "anime", [r"spy\s*x\s*family", r"\bloid\b", r"\byor\b", r"\banya\b"]),
    ("oshinoko", "anime", [r"oshi\s*no\s*ko", r"\baqua\s+hoshino\b"]),
    ("hellsing", "anime", [r"\bhellsing\b", r"\balucard\b"]),
    ("akamegakill", "anime", [r"akame\s*ga\s*kill", r"\btatsumi\b", r"\besdeath\b"]),
    ("overlord", "anime", [r"\boverlord\b", r"\bainz\b"]),
    ("kakegurui", "anime", [r"kakegurui", r"\byumeko\b"]),
    ("assassinationclassroom", "anime", [r"assassination\s*classroom", r"\bkoro\s*sensei\b"]),
    ("cowboybebop", "anime", [r"cowboy\s*bebop", r"\bspike\s+spiegel\b"]),
    ("gachiakuta", "anime", [r"gachiakuta", r"\brudo\b"]),

    # Videojuegos
    ("fnaf", "videojuego", [r"\bfnaf\b", r"five\s*nights", r"\bfreddy\b", r"\bspringtrap\b", r"\bwilliam\s+afton\b", r"\bfoxy\b"]),
    ("undertale", "videojuego", [r"\bundertale\b", r"\bsans\b", r"\bpapyrus\b", r"\bchara\b", r"\bundyne\b", r"\basgore\b", r"\bgaster\b"]),
    ("deltarune", "videojuego", [r"\bdeltarune\b", r"\bspamton\b", r"\bjevil\b", r"\bkris\b"]),
    ("leagueoflegends", "videojuego", [r"league\s*of\s*legends", r"\blol\b", r"\barcane\b", r"\bjinx\b", r"\bvi\b", r"\bekko\b", r"\bviego\b", r"\byasuo\b", r"\bzed\b", r"\bjhin\b", r"\bmordekaiser\b", r"\baatrox\b", r"\bsylas\b", r"\bkayn\b", r"\bvex\b"]),
    ("genshin", "videojuego", [r"genshin", r"\bzhongli\b", r"\braiden\b", r"\bhutao\b", r"\bfurina\b", r"\bharlequin\b", r"\barlecchino\b", r"\btartaglia\b", r"\bxiao\b"]),
    ("hollowknight", "videojuego", [r"hollow\s*knight", r"\bsilksong\b", r"\bhornet\b"]),
    ("eldenring", "videojuego", [r"elden\s*ring", r"\bmalenia\b", r"\bradah?n\b", r"\bmesmer\b"]),
    ("darksouls", "videojuego", [r"dark\s*souls", r"\bartorias\b", r"\bsoul\s+of\s+cinder\b"]),
    ("godofwar", "videojuego", [r"god\s*of\s*war", r"\bkratos\b", r"\batreus\b"]),
    ("sonic", "videojuego", [r"\bsonic\b", r"\bshadow\s+the\s+hedgehog\b", r"\beggman\b"]),
    ("mario", "videojuego", [r"super\s*mario", r"\bbowser\b", r"\bmario\s+bros\b"]),
    ("zelda", "videojuego", [r"\bzelda\b", r"\bganondorf\b"]),
    ("minecraft", "videojuego", [r"\bminecraft\b", r"\bherobrine\b", r"\bsteve\b", r"\bwarden\b"]),
    ("cuphead", "videojuego", [r"\bcuphead\b", r"\bking\s+dice\b"]),
    ("poppyplaytime", "videojuego", [r"poppy\s*playtime", r"\bhuggy\s+wuggy\b", r"\bcatnap\b"]),
    ("residentevil", "videojuego", [r"resident\s*evil", r"\bleon\s+kennedy\b", r"\bada\s+wong\b", r"\bnemesis\b", r"\bwesker\b", r"\bdimitrescu\b"]),
    ("silenthill", "videojuego", [r"silent\s*hill", r"\bpyramid\s+head\b"]),
    ("devilmaycry", "videojuego", [r"devil\s*may\s*cry", r"\bdante\b", r"\bvergil\b"]),
    ("persona", "videojuego", [r"\bpersona\s*[345]\b", r"\bjoker\s+persona\b"]),
    ("mortalkombat", "videojuego", [r"mortal\s*kombat", r"\bscorpion\b", r"\bsub\s*-?\s*zero\b"]),
    ("streetfighter", "videojuego", [r"street\s*fighter", r"\bryu\b", r"\bakuma\b"]),
    ("doom", "videojuego", [r"\bdoom\b", r"\bdoom\s*slayer\b"]),
    ("cyberpunk", "videojuego", [r"cyberpunk", r"\bdavid\s+martinez\b", r"\blucy\b", r"\bjohnny\s+silverhand\b"]),
    ("valorant", "videojuego", [r"\bvalorant\b", r"\bjett\b", r"\bomen\b"]),
    ("fortnite", "videojuego", [r"\bfortnite\b"]),
    ("brawlstars", "videojuego", [r"brawl\s*stars"]),
    ("reddead", "videojuego", [r"red\s*dead", r"\barthur\s+morgan\b"]),
    ("tlou", "videojuego", [r"last\s*of\s*us", r"\bjoel\b", r"\bellie\b"]),
    ("gta", "videojuego", [r"\bgta\b", r"grand\s*theft"]),
    ("omori", "videojuego", [r"\bomori\b"]),
    ("ultrakill", "videojuego", [r"\bultrakill\b"]),
    ("bendy", "videojuego", [r"\bbendy\b"]),
    ("ddlc", "videojuego", [r"doki\s*doki", r"\bmonika\b"]),
    ("balatro", "videojuego", [r"\bbalatro\b"]),
    ("expedition33", "videojuego", [r"expedition\s*33", r"clair\s*obscur"]),
    ("wukong", "videojuego", [r"black\s*myth", r"\bwukong\b"]),

    # Cómics / Películas / Series
    ("marvel", "comic", [r"\bmarvel\b", r"\biron\s*man\b", r"\bthor\b", r"\bhulk\b", r"\bthanos\b", r"\bdeadpool\b", r"\bwolverine\b", r"\bvenom\b", r"\bdr\.?\s*strange\b", r"\bmoon\s*knight\b", r"\bloki\b", r"\bscarlet\s+witch\b", r"\bmagneto\b", r"\bcarnage\b"]),
    ("spiderman", "comic", [r"spider\s*-?\s*man", r"\bmiles\s+morales\b", r"\bpeter\s+parker\b", r"\bduende\s+verde\b", r"\bspider\s*-?\s*verse\b"]),
    ("batman", "comic", [r"\bbatman\b", r"\bjoker\b", r"\bbruced?\s*wayne\b", r"\bnightwing\b", r"\bred\s+hood\b", r"\bbane\b"]),
    ("dc", "comic", [r"\bdc\s*comics\b", r"\bsuperman\b", r"\bflash\b", r"\bdarkseid\b", r"\bharley\s+quinn\b", r"\baquaman\b", r"\blinterna\s+verde\b"]),
    ("invincible", "comic", [r"\binvincible\b", r"\binvencible\b", r"\bomni\s*-?\s*man\b", r"\bmark\s+grayson\b", r"\bconquest\b", r"\bthragg\b"]),
    ("theboys", "serie", [r"the\s*boys", r"\bhomelander\b", r"\bpatriota\b", r"\bbutcher\b", r"\bsoldier\s+boy\b"]),
    ("starwars", "pelicula", [r"star\s*wars", r"\bdarth\s+vader\b", r"\banakin\b", r"\bobi\s*-?\s*wan\b", r"\bdarth\s+maul\b", r"\bluke\s+skywalker\b"]),
    ("strangerthings", "serie", [r"stranger\s*things", r"\bvecna\b", r"\beddie\s+munson\b"]),
    ("squidgame", "serie", [r"juego\s+del\s+calamar", r"squid\s*game"]),
    ("hazbinhotel", "serie", [r"hazbin\s*hotel", r"\balastor\b", r"\bhelluva\s*boss\b", r"\blucifer\s+morningstar\b"]),
    ("breakingbad", "serie", [r"breaking\s*bad", r"\bwalter\s+white\b", r"\bheisenberg\b"]),
    ("harrypotter", "pelicula", [r"harry\s*potter", r"\bvoldemort\b", r"\bsnape\b"]),
    ("lotr", "pelicula", [r"se[nñ]or\s+de\s+los\s+anillos", r"\bsauron\b", r"\bgandalf\b", r"\baragorn\b"]),
    ("gravityfalls", "serie", [r"gravity\s*falls", r"\bbill\s+cipher\b"]),
    ("rickymorty", "serie", [r"rick\s*(y|and)\s*morty"]),
    ("ben10", "serie", [r"ben\s*10"]),
    ("horadeaventura", "serie", [r"hora\s+de\s+aventura", r"\bfinn\b.*\bjake\b", r"\bmarceline\b", r"\brey\s+helado\b"]),
    ("stevenuniverse", "serie", [r"steven\s*universe"]),
    ("murderdrones", "serie", [r"murder\s*drones"]),
    ("digitalcircus", "serie", [r"digital\s*circus", r"circo\s+digital", r"\bpomni\b"]),
    ("creepypasta", "terror", [r"\bslenderman\b", r"\bjeff\s+the\s+killer\b", r"\bcreepypasta\b", r"\bbackrooms\b", r"\bscp\b"]),
]

FRANCHISE_RULES += [
    ('hellsparadise', 'anime', [r"hell'?s\s*paradise|jigokuraku|gabimaru"]),
    ('devilman', 'anime', [r"devil\s*man|akira\s+fudou?"]),
    ('konosuba', 'anime', [r"konosuba|kazuma\s+sat"]),
    ('higurashi', 'anime', [r"higurashi"]),
    ('windbreaker', 'anime', [r"wind\s*breaker"]),
    ('noragami', 'anime', [r"noragami"]),
    ('bocchi', 'anime', [r"bocchi"]),
    ('eminence', 'anime', [r"eminence\s+in\s+shadow|i\s+am\s+atomic"]),
    ('shieldhero', 'anime', [r"tate\s+no\s+yuusha|shield\s+hero"]),
    ('neverland', 'anime', [r"neverland"]),
    ('classroomelite', 'anime', [r"youkoso\s+jitsuryoku|classroom\s+of\s+the\s+elite|ayanokoji"]),
    ('mashle', 'anime', [r"mashle|mash\s+burnedead"]),
    ('franxx', 'anime', [r"franxx"]),
    ('bisque', 'anime', [r"bisque\s+doll"]),
    ('novias', 'anime', [r"100\s*novias|100-nin"]),
    ('theboxer', 'webtoon', [r"the\s+boxer"]),
    ('overwatch', 'videojuego', [r"overwatch"]),
    ('plantasvszombies', 'videojuego', [r"plantas?\s+vs\.?\s+zombies|plants\s+vs\.?\s+zombies"]),
    ('andyleyley', 'videojuego', [r"andy\s+and\s+leyley"]),
    ('danganronpa', 'videojuego', [r"danganronpa"]),
    ('pikmin', 'videojuego', [r"pikmin"]),
    ('isaac', 'videojuego', [r"binding\s+of\s+isaac"]),
    ('dontstarve', 'videojuego', [r"don'?t\s+starve"]),
    ('amongus', 'videojuego', [r"among\s+us"]),
    ('kungfupanda', 'pelicula', [r"kung\s*fu\s*panda"]),
]

COMPILED_FRANCHISE_RULES = [
    (slug, medium, re.compile("|".join(patterns), re.IGNORECASE))
    for slug, medium, patterns in FRANCHISE_RULES
]


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    norm = re.sub(r"[^a-zA-Z0-9]+", "-", norm).strip("-").lower()
    return norm


def parse_iso8601_duration(duration: str) -> int:
    """Convierte duración ISO-8601 de YouTube (PT1H2M30S) a segundos."""
    match = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?",
        duration or "",
    )
    if not match:
        return 0
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def format_duration(seconds: int) -> str:
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def duration_bucket(seconds: int) -> str:
    if seconds < 180:
        return "menos de 3 minutos"
    if seconds <= 300:
        return "3 a 5 minutos"
    return "mas de 5 minutos"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def parse_channel_identifier(url: str) -> tuple[str, str]:
    """
    Devuelve (tipo, valor) para resolver una URL de canal de YouTube:
      - ("id", "UC...")
      - ("handle", "@Handle")
      - ("username", "ckanzeer")
    """
    parsed = urlparse(url.strip())
    path = unquote(parsed.path).strip("/")

    if path.startswith("channel/"):
        return ("id", path.split("/", 1)[1].strip("/"))
    if path.startswith("@"):
        return ("handle", path.split("/", 1)[0])
    if path.startswith("user/"):
        return ("username", path.split("/", 1)[1].strip("/"))
    raise ValueError(f"Formato de URL de canal no soportado: {url}")


# ---------------------------------------------------------------------------
# Cliente mínimo de YouTube Data API v3
# ---------------------------------------------------------------------------

class YouTubeClient:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.session = requests.Session()

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        query = {**params, "key": self.api_key}
        resp = self.session.get(f"{YOUTUBE_API_BASE}/{endpoint}", params=query, timeout=30)
        if resp.status_code != 200:
            raise RuntimeError(
                f"YouTube API error {resp.status_code} en {endpoint}: {resp.text[:400]}"
            )
        return resp.json()

    def resolve_channel(self, url: str) -> dict[str, str]:
        id_type, value = parse_channel_identifier(url)
        params: dict[str, Any] = {"part": "id,snippet,contentDetails"}
        if id_type == "id":
            params["id"] = value
        elif id_type == "handle":
            params["forHandle"] = value
        elif id_type == "username":
            params["forUsername"] = value

        data = self._get("channels", params)
        items = data.get("items", [])

        # Respaldo para handles con punto final (ej. @ZanDeRMusic.) si forHandle no responde
        if not items and id_type == "handle" and value.endswith("."):
            params["forHandle"] = value.rstrip(".")
            data = self._get("channels", params)
            items = data.get("items", [])

        if not items:
            raise RuntimeError(f"No se pudo resolver el canal: {url}")

        item = items[0]
        uploads = (
            item.get("contentDetails", {})
            .get("relatedPlaylists", {})
            .get("uploads", "")
        )
        if not uploads:
            raise RuntimeError(f"No se encontró la playlist de subidas para: {url}")

        return {
            "channel_id": item["id"],
            "channel_title": item.get("snippet", {}).get("title", ""),
            "uploads_playlist_id": uploads,
            "avatar": item.get("snippet", {}).get("thumbnails", {}).get("medium", {}).get("url", ""),
        }

    def fetch_playlist_video_ids(
        self, playlist_id: str, max_videos: int | None = None
    ) -> list[str]:
        video_ids: list[str] = []
        page_token: str | None = None

        while True:
            batch_size = 50
            if max_videos is not None:
                remaining = max_videos - len(video_ids)
                if remaining <= 0:
                    break
                batch_size = min(50, remaining)

            params: dict[str, Any] = {
                "part": "contentDetails",
                "playlistId": playlist_id,
                "maxResults": batch_size,
            }
            if page_token:
                params["pageToken"] = page_token

            data = self._get("playlistItems", params)
            for item in data.get("items", []):
                vid = item.get("contentDetails", {}).get("videoId")
                if vid:
                    video_ids.append(vid)

            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return video_ids

    def fetch_videos_details(self, video_ids: list[str]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for i in range(0, len(video_ids), 50):
            chunk = video_ids[i : i + 50]
            data = self._get(
                "videos",
                {
                    "part": "snippet,contentDetails,liveStreamingDetails,statistics",
                    "id": ",".join(chunk),
                },
            )
            results.extend(data.get("items", []))
        return results


# ---------------------------------------------------------------------------
# Clasificación y filtrado
# ---------------------------------------------------------------------------

def evaluate_video(
    video: dict[str, Any],
    overrides: dict[str, Any],
) -> tuple[bool, str]:
    """
    Devuelve (aceptado, motivo_si_se_descarta).
    """
    vid = video["id"]
    snippet = video.get("snippet", {})
    content = video.get("contentDetails", {})
    live_details = video.get("liveStreamingDetails") or {}

    title = snippet.get("title", "")
    if re.search(r"\b(review|unboxing|reacciona|curiosidades|quedada|videoblog|casilla de correo)\b", title, re.IGNORECASE):
        return False, "no_es_rap"
    category_id = str(snippet.get("categoryId", ""))
    live_status = snippet.get("liveBroadcastContent", "none")
    duration_sec = parse_iso8601_duration(content.get("duration", ""))

    exclude_ids = set(overrides.get("exclude_ids", []))
    include_ids = set(overrides.get("include_ids", []))

    if vid in exclude_ids:
        return False, "manual_exclude"
    if vid in include_ids:
        return True, "manual_include"

    # 1) Directos activos o programados
    if live_status in ("live", "upcoming"):
        return False, f"directo_{live_status}"

    # 2) Duración nula o VOD de directo muy largo
    if duration_sec == 0:
        return False, "sin_duracion_o_directo"
    if duration_sec > MAX_SONG_DURATION_SECONDS:
        return False, f"duracion_excedida_{duration_sec}s"

    # 3) Shorts (duración <=65s o etiqueta #shorts en título/descripción)
    if duration_sec <= SHORTS_MAX_SECONDS:
        return False, f"short_duracion_{duration_sec}s"
    if SHORTS_TAG_RE.search(title) or (
        duration_sec <= 185 and SHORTS_TAG_RE.search(description)
    ):
        return False, "short_hashtag"

    # 4) Exclusiones fuertes (teasers, instrumentales, reacciones, compilaciones, directos)
    if HARD_EXCLUDE_RE.search(title):
        return False, "filtro_exclusion_fuerte"

    # Si tuvo liveStreamingDetails y el título/descripción huele a directo (no estreno musical)
    if live_details and re.search(r"\b(directo|stream|en\s+vivo|q&a|charlando)\b", title, re.IGNORECASE):
        return False, "directo_vod"

    # 5) Filtro general de videos que NO son raps o canciones
    has_exclude = bool(EXCLUDE_RE.search(title))
    has_positive = bool(POSITIVE_RE.search(title))
    is_music_category = category_id == "10"

    if has_exclude:
        # Solo permitimos si claramente tiene palabras de rap/canción y NO es despedida/anuncio
        strong_non_song = re.search(
            r"\b(adi[oó]s|despedida|retiro|comunicado|anuncio|aviso|gracias\s+por|muchas\s+gracias|vlog|q&a|preguntas\s+y\s+respuestas|sorteo|unboxing|podcast|entrevista)\b",
            title,
            re.IGNORECASE,
        )
        es_rap = re.search(r"\b(rap|cypher)\b", title, re.IGNORECASE)
        siempre = re.search(r"\b(vlog|q&a|sorteo|unboxing|podcast|entrevista|comunicado|anuncio|aviso)\b", title, re.IGNORECASE)
        if siempre or (not es_rap and (strong_non_song or not has_positive)):
            return False, "no_es_rap"

    # Si no es categoría Música y no tiene ningún indicador positivo ni patrón de franquicia,
    # revisamos la descripción brevemente antes de descartar.
    if not is_music_category and not has_positive:
        desc_has_music = bool(
            re.search(
                r"\b(rap|canci[oó]n|letra|lyrics|beat|prod\.?|instrumental|spotify|mezcla|master)\b",
                description,
                re.IGNORECASE,
            )
        )
        if not desc_has_music:
            return False, "sin_indicios_musicales"

    return True, "ok"


AMBIGUAS = {"raiden","zeus","hades","buda","shiva","loki","tesla","apolo","adan","adán","xiao","ban","law","power","ace","vi","cell","asta","yami","light","momo","aki","rem","sh","sho","flash","bane","roger","pain","fate","saber","lol","joel","omen","lucy","kira","dio","levi","nagi","kaiser","arthur","steve","dante","joker","venom","butcher"}


def menciona(pattern: re.Pattern, text: str) -> bool:
    """Una palabra ambigua solo cuenta si va como 'rap de X' o 'rap X'."""
    for m in pattern.finditer(text):
        if m.group(0).lower() not in AMBIGUAS or re.search(r"\brap\s+(de\s+|del\s+)?$", text[:m.start()], re.IGNORECASE):
            return True
    return False


def classify_video(
    video: dict[str, Any],
    channel_name: str,
    group_name: str,
    overrides: dict[str, Any],
) -> dict[str, Any]:
    vid = video["id"]
    snippet = video.get("snippet", {})
    content = video.get("contentDetails", {})

    title = snippet.get("title", "").strip()
    description = snippet.get("description", "")
    published_at = snippet.get("publishedAt", "")
    year = published_at[:4] if len(published_at) >= 4 else "desconocido"
    duration_sec = parse_iso8601_duration(content.get("duration", ""))
    bucket = duration_bucket(duration_sec)

    franchises: list[str] = []
    media: set[str] = set()
    # Solo el título: las descripciones enlazan otros raps y mezclaban series
    for slug, medium, pattern in COMPILED_FRANCHISE_RULES:
        if menciona(pattern, title):
            franchises.append(slug)
            media.add(medium)
    if re.search(r"tameemon", title, re.IGNORECASE) and "genshin" in franchises:
        franchises.remove("genshin")

    if re.search(r"\banime\b|\bmanga\b", title, re.IGNORECASE):
        media.add("anime")
    if "anime" in media:
        media.discard("videojuego")  # nunca van juntos
    elif not media:
        media.add("videojuego" if re.search(r"\bvideojuego\b", title, re.IGNORECASE) else "sin_clasificar")

    # Tipo de tema / colaboración
    format_tags: list[str] = []
    if re.search(r"\bcypher\b", title, re.IGNORECASE):
        format_tags.append("cypher")
    if re.search(r"\bbatalla\b|\bvs\.?\b", title, re.IGNORECASE):
        format_tags.append("batalla")
    if re.search(r"\b(ft\.?|feat\.?|con\s+@)\b", title, re.IGNORECASE) or "cypher" in format_tags:
        format_tags.append("colaboracion")
    else:
        format_tags.append("solitario")
    if re.search(r"\bcover\b", title, re.IGNORECASE):
        format_tags.append("cover")
    if re.search(r"\bparodia\b", title, re.IGNORECASE):
        format_tags.append("parodia")
    if re.search(r"\bremix\b", title, re.IGNORECASE):
        format_tags.append("remix")

    # Etiquetas planas listas para Tic-Tac-Toe
    tags: list[str] = []
    for item in [*sorted(media), *franchises, bucket, year, *format_tags]:
        if item not in tags:
            tags.append(item)

    # Overrides manuales por video_id
    custom_tags = overrides.get("tag_overrides", {}).get(vid)
    if isinstance(custom_tags, list) and custom_tags:
        tags = custom_tags

    return {
        "video_id": vid,
        "title": title,
        "url": f"https://www.youtube.com/watch?v={vid}",
        "channel_name": channel_name,
        "group": group_name,
        "published_at": published_at,
        "year": int(year) if year.isdigit() else year,
        "duration_seconds": duration_sec,
        "duration_formatted": format_duration(duration_sec),
        "duration_bucket": bucket,
        "media": sorted(media),
        "franchises": franchises,
        "tags": tags,
        "category_line": f"{title} | {channel_name} - " + " - ".join(tags),
    }


# ---------------------------------------------------------------------------
# Generación de salida Markdown
# ---------------------------------------------------------------------------

def render_markdown(raps: list[dict[str, Any]], channels_cfg: dict[str, list[dict[str, str]]]) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Catálogo de Raps para Tic-Tac-Toe",
        "",
        f"> Última actualización: **{now_str}** · Total de raps indexados: **{len(raps)}**",
        "",
    ]

    by_channel: dict[str, list[dict[str, Any]]] = {}
    for rap in raps:
        by_channel.setdefault(rap["channel_name"], []).append(rap)

    for group_name, channel_list in channels_cfg.items():
        group_count = sum(len(by_channel.get(ch["name"], [])) for ch in channel_list)
        lines.append(f"## {group_name} ({len(channel_list)} canales · {group_count} raps)")
        lines.append("")

        for ch in channel_list:
            cname = ch["name"]
            items = sorted(
                by_channel.get(cname, []),
                key=lambda x: x.get("published_at", ""),
                reverse=True,
            )
            lines.append(f"### {cname} ({len(items)})")
            lines.append("")
            if not items:
                lines.append("_Sin raps registrados aún._")
                lines.append("")
                continue

            for item in items:
                tags_str = " - ".join(item["tags"])
                lines.append(
                    f"- [{item['title']}]({item['url']}) | {cname} - {tags_str}"
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Flujo principal
# ---------------------------------------------------------------------------

def run(api_key: str, full_scan: bool = False, max_per_channel: int | None = None) -> None:
    channels_cfg: dict[str, list[dict[str, str]]] = load_json(CHANNELS_FILE, {})
    overrides: dict[str, Any] = load_json(OVERRIDES_FILE, {"exclude_ids": [], "include_ids": [], "tag_overrides": {}})
    state: dict[str, Any] = load_json(STATE_JSON_FILE, {"channels": {}, "last_run": None})
    existing_raps_list: list[dict[str, Any]] = load_json(RAPS_JSON_FILE, [])
    existing_discarded: dict[str, Any] = load_json(DISCARDED_JSON_FILE, {})

    raps_by_id: dict[str, dict[str, Any]] = {
        r["video_id"]: r for r in existing_raps_list if "video_id" in r
    }

    yt = YouTubeClient(api_key)
    new_count = 0
    failed: list[str] = []
    discarded_count = 0

    for group_name, channel_list in channels_cfg.items():
        for ch in channel_list:
            try:
                name = ch["name"]
                url = ch["url"]
                cached = state.setdefault("channels", {}).get(name)

                if not cached or not cached.get("avatar") or cached.get("url") != url:
                    print(f"[RESOLVIENDO] {name} ({url})...")
                    resolved = yt.resolve_channel(url)
                    cached = {
                        "url": url,
                        "group": group_name,
                        **resolved,
                    }
                    state["channels"][name] = cached

                uploads_id = cached["uploads_playlist_id"]
                scan_limit = max_per_channel if max_per_channel is not None else (
                    None if full_scan or not state.get("last_run") else RECENT_SCAN_LIMIT
                )

                print(f"[ESCANEANDO] {group_name} / {name} (límite={scan_limit or 'todo'})...")
                all_ids = yt.fetch_playlist_video_ids(uploads_id, max_videos=scan_limit)

                # En modo incremental solo pedimos detalles de videos nuevos
                if full_scan:
                    ids_to_fetch = all_ids
                else:
                    ids_to_fetch = [
                        vid for vid in all_ids
                        if vid not in raps_by_id and vid not in existing_discarded
                    ]

                if not ids_to_fetch:
                    print(f"  -> Sin videos nuevos para {name}.")
                    continue

                details = yt.fetch_videos_details(ids_to_fetch)
                for video in details:
                    vid = video["id"]
                    ok, reason = evaluate_video(video, overrides)
                    if ok:
                        entry = classify_video(video, name, group_name, overrides)
                        if vid not in raps_by_id:
                            new_count += 1
                        raps_by_id[vid] = entry
                        existing_discarded.pop(vid, None)
                    else:
                        discarded_count += 1
                        raps_by_id.pop(vid, None)
                        existing_discarded[vid] = {
                            "video_id": vid,
                            "channel_name": name,
                            "group": group_name,
                            "title": video.get("snippet", {}).get("title", ""),
                            "published_at": video.get("snippet", {}).get("publishedAt", ""),
                            "reason": reason,
                        }
            except Exception as exc:  # sigue con los demás canales
                failed.append(ch["name"])
                print(f"  [ERROR] {ch['name']}: {str(exc).replace(api_key, '***')}", file=sys.stderr)

    if failed and len(failed) == sum(len(c) for c in channels_cfg.values()):
        sys.exit("Fallaron todos los canales; no se guardó nada.")

    # 4: forzar include_ids aunque ya estuvieran descartados, y reaplicar etiquetas
    owners = {c.get("channel_id"): (n, c.get("group", "")) for n, c in state["channels"].items()}
    missing = [v for v in overrides.get("include_ids", []) if v not in raps_by_id]
    for video in yt.fetch_videos_details(missing) if missing else []:
        owner = owners.get(video.get("snippet", {}).get("channelId"))
        if owner:
            raps_by_id[video["id"]] = classify_video(video, *owner, overrides)
            existing_discarded.pop(video["id"], None)
    # Reclasificar TODO el catálogo con las reglas actuales (sin gastar cuota)
    views = {vid: r["views"] for vid, r in raps_by_id.items() if "views" in r}
    for vid, r in list(raps_by_id.items()):
        video = {"id": vid, "snippet": {"title": r["title"], "publishedAt": r.get("published_at", "")},
                 "contentDetails": {"duration": f"PT{r.get('duration_seconds', 0)}S"}}
        raps_by_id[vid] = classify_video(video, r["channel_name"], r.get("group", ""), overrides)

    # Vistas de todo el catálogo (1 unidad de cuota por cada 50 videos)
    try:
        for video in yt.fetch_videos_details(list(raps_by_id)):
            count = video.get("statistics", {}).get("viewCount")
            if count is not None:
                views[video["id"]] = int(count)
    except Exception as exc:
        print(f"  [AVISO] No se actualizaron las vistas: {str(exc).replace(api_key, '***')}", file=sys.stderr)
    for vid, count in views.items():
        if vid in raps_by_id:
            raps_by_id[vid]["views"] = count

    for vid, tags in overrides.get("tag_overrides", {}).items():
        if vid in raps_by_id and tags:
            r = raps_by_id[vid]
            r["tags"] = tags
            r["category_line"] = f"{r['title']} | {r['channel_name']} - " + " - ".join(tags)

    # Reaplicar exclude_ids por si se agregó un video_id manualmente después
    for exc_id in overrides.get("exclude_ids", []):
        raps_by_id.pop(exc_id, None)

    sorted_raps = sorted(
        raps_by_id.values(),
        key=lambda x: (x.get("group", ""), x.get("channel_name", ""), x.get("published_at", "")),
        reverse=False,
    )
    # Dentro de cada canal, más reciente primero
    sorted_raps.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    sorted_raps.sort(key=lambda x: (x.get("group", ""), x.get("channel_name", "")))

    state["last_run"] = datetime.now(timezone.utc).isoformat()

    save_json(RAPS_JSON_FILE, sorted_raps)
    save_json(DISCARDED_JSON_FILE, existing_discarded)
    save_json(STATE_JSON_FILE, state)
    save_json(DATA_DIR / "avatars.json", {n: c.get("avatar", "") for n, c in state["channels"].items()})

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CATALOG_MD_FILE.write_text(render_markdown(sorted_raps, channels_cfg), encoding="utf-8")

    print(
        f"\nListo: {new_count} raps nuevos agregados, {discarded_count} videos descartados. "
        f"Total en catálogo: {len(sorted_raps)}."
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Indexa y clasifica raps de YouTube para Tic-Tac-Toe usando YouTube Data API v3."
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Reescanea todo el historial de los 25 canales (ignora la caché incremental).",
    )
    parser.add_argument(
        "--max-per-channel",
        type=int,
        default=None,
        help="Opcional: limita cuántos videos revisar por canal (útil para pruebas).",
    )
    args = parser.parse_args()

    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        print(
            "ERROR: define la variable de entorno YOUTUBE_API_KEY antes de ejecutar el script.",
            file=sys.stderr,
        )
        sys.exit(1)

    run(api_key=api_key, full_scan=args.full, max_per_channel=args.max_per_channel)


if __name__ == "__main__":
    main()
