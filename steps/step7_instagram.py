# -*- coding: utf-8 -*-
"""
ADIM 7 - INSTAGRAM'A YUKLEME (Buffer uzerinden)

Video once dogrudan Buffer'a yuklenir, sonra Reel olarak paylasilir.
Gereken tek gizli bilgi: BUFFER_API_KEY (GitHub > Settings > Secrets).

Elle kullanim:
    python -m steps.step7_instagram kontrol          # hicbir sey paylasmaz
    python -m steps.step7_instagram paylas KLASOR    # KLASOR'deki ilk videoyu paylasir
    python -m steps.step7_instagram hepsi KLASOR     # hepsini sirayla, aralikli paylasir
"""
import base64
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import requests

import config
from utils import logger

API = "https://api.buffer.com"
YUKLEME = "https://uploads.buffer.com/uploads"
TEK_PARCA_SINIRI = 100 * 1000 * 1000      # Buffer: tek istekte en fazla 100 MB
METIN_SINIRI = 2200
ETIKET_SINIRI = 5

# Bu calismada Instagram'a gonderilen video sayisi (saat araligi icin)
_gonderilen = 0


class InstagramHatasi(Exception):
    pass


def _basliklar() -> Dict[str, str]:
    if not config.BUFFER_API_KEY:
        raise InstagramHatasi("BUFFER_API_KEY tanimli degil (GitHub > Settings > Secrets).")
    return {"Authorization": f"Bearer {config.BUFFER_API_KEY}"}


def _sorgu(metin: str, degiskenler: Optional[Dict] = None) -> Dict[str, Any]:
    """GraphQL istegi. Tekrar denemez: ayni gonderi iki kez paylasilmasin."""
    try:
        c = requests.post(API, headers=_basliklar(), timeout=90,
                          json={"query": metin, "variables": degiskenler or {}})
    except requests.RequestException as e:
        raise InstagramHatasi(f"Buffer'a ulasilamadi: {type(e).__name__}") from None
    if c.status_code == 401:
        raise InstagramHatasi("Buffer anahtari gecersiz veya suresi dolmus (401).")
    try:
        veri = c.json()
    except ValueError:
        raise InstagramHatasi(f"Buffer beklenmeyen cevap verdi (HTTP {c.status_code}).") from None
    if veri.get("errors"):
        raise InstagramHatasi("Buffer hatasi: " + " | ".join(
            str(h.get("message")) for h in veri["errors"])[:600])
    if c.status_code != 200 or not veri.get("data"):
        raise InstagramHatasi(f"Buffer hatasi (HTTP {c.status_code}): {str(veri)[:300]}")
    return veri["data"]


def kanal_bul() -> Dict[str, str]:
    """Bagli Instagram kanalini bulur. Birden fazlaysa INSTAGRAM_HESABI secer."""
    orglar = _sorgu("query { account { organizations { id } } }")["account"]["organizations"]
    bulunan = []
    for org in orglar:
        kanallar = _sorgu(
            "query K($g: ChannelsInput!) { channels(input: $g) "
            "{ id name service isDisconnected isLocked } }",
            {"g": {"organizationId": org["id"]}},
        )["channels"]
        bulunan += [dict(k, org=org["id"]) for k in kanallar
                    if k["service"] == "instagram"]

    istenen = config.INSTAGRAM_HESABI.strip().lstrip("@").lower()
    if istenen:
        bulunan = [k for k in bulunan if str(k["name"]).lstrip("@").lower() == istenen]
    if not bulunan:
        raise InstagramHatasi("Buffer'da uygun Instagram hesabi bulunamadi.")
    if len(bulunan) > 1:
        raise InstagramHatasi(
            "Birden fazla Instagram hesabi bagli, hangisi oldugu belirsiz: "
            + ", ".join(str(k["name"]) for k in bulunan)
            + ". config.py icindeki INSTAGRAM_HESABI'ni doldur.")
    kanal = bulunan[0]
    if kanal.get("isDisconnected") or kanal.get("isLocked"):
        raise InstagramHatasi(
            f"@{kanal['name']} Buffer'da kopuk veya kilitli. buffer.com'dan yeniden bagla.")
    return kanal


def metin_hazirla(senaryo: Dict[str, Any]) -> str:
    """Baslik + aciklama. Instagram icin en fazla 5 etiket birakir."""
    aciklama = str(senaryo.get("aciklama", "")).strip()
    etiketler = []
    for e in re.findall(r"#\w+", aciklama):
        if e.lower() not in ("#shorts", "#short", "#youtubeshorts", "#youtube") \
                and e.lower() not in [x.lower() for x in etiketler]:
            etiketler.append(e)
    govde = re.sub(r"#\w+", "", aciklama)
    govde = re.sub(r"[ \t]+", " ", govde)
    govde = re.sub(r"\s*\n\s*\n\s*", "\n\n", govde).strip()
    son = " ".join(etiketler[:ETIKET_SINIRI])
    bas = f"{str(senaryo['baslik']).strip()}\n\n{govde}".strip()
    bas = bas[:METIN_SINIRI - len(son) - 2].rstrip()
    return f"{bas}\n\n{son}".strip()


def _dosya_yukle(video: Path, org: str) -> str:
    boyut = video.stat().st_size
    if boyut > TEK_PARCA_SINIRI:
        raise InstagramHatasi(f"Video cok buyuk ({boyut / 1e6:.0f} MB, sinir 100 MB).")

    def b64(s: str) -> str:
        return base64.b64encode(s.encode("utf-8")).decode("ascii")

    basliklar = dict(_basliklar(), **{
        "Tus-Resumable": "1.0.0",
        "Content-Type": "application/offset+octet-stream",
        "Upload-Length": str(boyut),
        "Upload-Metadata": f"filename {b64('video.mp4')},organizationId {b64(org)}",
    })
    hata = ""
    for deneme in range(1, 4):
        bekle = 15 * deneme
        try:
            with video.open("rb") as f:
                c = requests.post(YUKLEME, headers=basliklar, data=f, timeout=300)
            if c.status_code in (200, 201):
                return c.json()["id"]
            hata = f"HTTP {c.status_code}: {c.text[:300]}"
            if c.status_code != 429 and c.status_code < 500:
                break                      # tekrar denemek ise yaramaz
            if c.headers.get("Retry-After", "").isdigit():
                bekle = min(int(c.headers["Retry-After"]), 300)
        except requests.RequestException as e:
            hata = type(e).__name__
        if deneme < 3:
            logger.uyari(f"  Buffer yuklemesi olmadi ({hata}), {bekle} sn sonra tekrar")
            time.sleep(bekle)
    raise InstagramHatasi(f"Video Buffer'a yuklenemedi: {hata}")


def _sonucu_bekle(gonderi_id: str, sure: int = 420) -> Optional[str]:
    """Yayinlanmasini bekler. Baglantiyi doner; sure dolarsa None."""
    son = time.time() + sure
    while time.time() < son:
        time.sleep(15)
        g = _sorgu(
            "query G($g: PostInput!) { post(input: $g) "
            "{ status externalLink error { message } } }", {"g": {"id": gonderi_id}},
        )["post"]
        if str(g["status"]).lower() == "sent":
            return g.get("externalLink") or "(baglanti verilmedi)"
        if str(g["status"]).lower() == "error":
            raise InstagramHatasi("Instagram yayinlamadi: "
                                  + str((g.get("error") or {}).get("message")))
    return None


def yukle(proje_dir: Path, senaryo: Dict[str, Any]) -> Optional[str]:
    """Videoyu Reel olarak paylasir. Gunun ilk videosu hemen, digerleri aralikli."""
    global _gonderilen

    if senaryo.get("instagram_id"):
        logger.uyari("Bu video zaten Instagram'a gonderilmis, atlandi.")
        return senaryo["instagram_id"]
    video = proje_dir / "video.mp4"
    if not video.exists():
        raise InstagramHatasi(f"Video bulunamadi: {video}")

    kanal = kanal_bul()
    logger.bilgi(f"Instagram hesabi: @{kanal['name']}")
    varlik = _dosya_yukle(video, kanal["org"])

    girdi = {
        "channelId": kanal["id"],
        "text": metin_hazirla(senaryo),
        "schedulingType": "automatic",
        "mode": "shareNow",
        "assets": [{"video": {"id": varlik}}],
        "metadata": {"instagram": {
            "type": "reel",
            "shouldShareToFeed": True,
            "isAiGenerated": config.INSTAGRAM_YZ_ETIKETI,
        }},
    }
    zaman = None
    if _gonderilen:
        zaman = datetime.now(timezone.utc) + timedelta(
            hours=config.INSTAGRAM_SAAT_ARALIGI * _gonderilen)
        girdi["mode"] = "customScheduled"
        girdi["dueAt"] = zaman.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    sonuc = _sorgu(
        "mutation P($g: CreatePostInput!) { createPost(input: $g) { __typename "
        "... on PostActionSuccess { post { id } } "
        "... on MutationError { message } } }", {"g": girdi},
    )["createPost"]
    if not sonuc.get("post"):
        raise InstagramHatasi(f"Gonderi olusturulamadi: {sonuc.get('message')}")

    gonderi_id = sonuc["post"]["id"]
    senaryo["instagram_id"] = gonderi_id
    _gonderilen += 1

    if zaman:
        tr = zaman + timedelta(hours=3)
        logger.ok(f"INSTAGRAM: {tr:%H:%M} icin planlandi (Turkiye saati)")
        return gonderi_id
    baglanti = _sonucu_bekle(gonderi_id)
    if baglanti:
        senaryo["instagram_link"] = baglanti
        logger.ok(f"INSTAGRAM'DA YAYINDA: {baglanti}")
    else:
        logger.uyari("Instagram hala isliyor; sonucu buffer.com'dan gorebilirsin.")
    return gonderi_id


def _elle(arg) -> int:
    try:
        if arg[:1] == ["kontrol"]:
            k = kanal_bul()
            logger.ok(f"Anahtar calisiyor, bagli hesap: @{k['name']}")
            print(f"::notice title=Instagram hazir::Bagli hesap @{k['name']}")
            return 0
        if arg[:1] in (["paylas"], ["hepsi"]) and len(arg) == 2:
            # Klasor adi tarihle basladigi icin siralama = ayet sirasi.
            # Biri basarisiz olursa durur; sira bozulmaz.
            sayi = 0
            for v in sorted(Path(arg[1]).rglob("video.mp4")):
                s = v.parent / "veri.json"
                if not s.exists():
                    continue
                senaryo = json.loads(s.read_text(encoding="utf-8"))
                logger.bilgi(f"Paylasilan video: {senaryo['baslik']} ({senaryo.get('etiket')})")
                yukle(v.parent, senaryo)
                sayi += 1
                print("::notice title=Instagram::"
                      + str(senaryo.get("instagram_link", "Buffer'da planlandi")))
                if arg[0] == "paylas":
                    break
            if sayi:
                return 0
            raise InstagramHatasi("Paylasilacak video bulunamadi.")
        print(__doc__)
        return 1
    except Exception as e:                            # noqa: BLE001
        logger.hata(str(e))
        print("::error title=Instagram::" + str(e).replace("%", "%25").replace("\n", " "))
        return 1


if __name__ == "__main__":
    sys.exit(_elle(sys.argv[1:]))
