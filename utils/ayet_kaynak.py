# -*- coding: utf-8 -*-
"""
AYET KAYNAGI
Kuran metnini ve Turkce meali guvenilir bir kaynaktan ceker.

ONEMLI: Ayet metni ASLA yapay zekaya yazdirilmaz. Yapay zeka harf atlayabilir,
kelime degistirebilir, uydurma ayet uretebilir. Bu yuzden metin her zaman
API'den birebir alinir ve dogrulanir.

Kaynak: alquran.cloud (ucretsiz, anahtar gerektirmez)
  - Arapca: quran-uthmani (Osmanli hatli standart metin)
  - Turkce: tr.diyanet (Diyanet Isleri Meali)
"""
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
from utils import logger

TEMEL_URL = "https://api.alquran.cloud/v1"

# Kuran'daki sure isimleri ve ayet sayilari (dogrulama icin)
# Toplam 114 sure, 6236 ayet
SURE_BILGISI_DOSYASI = "sure_bilgisi.json"


class AyetHatasi(Exception):
    pass


# Surelerin Turkce adlari (Diyanet yazimi). Ekranda ve basliklarda bunlar
# kullanilir; API'nin verdigi "Al-An'aam" gibi yazimlar Turk izleyiciye yabanci.
TURKCE_SURE_ADLARI = [
    "Fâtiha", "Bakara", "Âl-i İmrân", "Nisâ", "Mâide", "En'âm", "A'râf",
    "Enfâl", "Tevbe", "Yûnus", "Hûd", "Yûsuf", "Ra'd", "İbrâhîm", "Hicr",
    "Nahl", "İsrâ", "Kehf", "Meryem", "Tâhâ", "Enbiyâ", "Hac", "Mü'minûn",
    "Nûr", "Furkân", "Şuarâ", "Neml", "Kasas", "Ankebût", "Rûm", "Lokmân",
    "Secde", "Ahzâb", "Sebe'", "Fâtır", "Yâsîn", "Sâffât", "Sâd", "Zümer",
    "Mü'min", "Fussilet", "Şûrâ", "Zuhruf", "Duhân", "Câsiye", "Ahkâf",
    "Muhammed", "Fetih", "Hucurât", "Kâf", "Zâriyât", "Tûr", "Necm", "Kamer",
    "Rahmân", "Vâkıa", "Hadîd", "Mücâdele", "Haşr", "Mümtehine", "Saf",
    "Cuma", "Münâfikûn", "Teğâbün", "Talâk", "Tahrîm", "Mülk", "Kalem",
    "Hâkka", "Meâric", "Nûh", "Cin", "Müzzemmil", "Müddessir", "Kıyâme",
    "İnsân", "Mürselât", "Nebe'", "Nâziât", "Abese", "Tekvîr", "İnfitâr",
    "Mutaffifîn", "İnşikâk", "Bürûc", "Târık", "A'lâ", "Gâşiye", "Fecr",
    "Beled", "Şems", "Leyl", "Duhâ", "İnşirâh", "Tîn", "Alak", "Kadr",
    "Beyyine", "Zilzâl", "Âdiyât", "Kâria", "Tekâsür", "Asr", "Hümeze", "Fîl",
    "Kureyş", "Mâûn", "Kevser", "Kâfirûn", "Nasr", "Tebbet", "İhlâs", "Felak",
    "Nâs",
]
assert len(TURKCE_SURE_ADLARI) == 114


def turkce_ad(sure_no: int, yedek: str = "") -> str:
    """Surenin Turkce adi; numara gecersizse yedek ad."""
    if 1 <= sure_no <= 114:
        return TURKCE_SURE_ADLARI[sure_no - 1]
    return yedek


# ------------------------------------------------------------------ ilerleme
def _ilerleme_dosyasi() -> Path:
    return config.DATA_DIR / "ayet_ilerleme.json"


def ilerleme_oku() -> Dict[str, Any]:
    """Kaldigimiz yeri dondurur."""
    yol = _ilerleme_dosyasi()
    if yol.exists():
        try:
            return json.loads(yol.read_text(encoding="utf-8"))
        except Exception:
            pass
    # Bastan basla: Fatiha 1. ayet
    return {"sure": 1, "ayet": 1, "tamamlanan_video": 0}


def ilerleme_yaz(sure: int, ayet: int, video_sayisi: int) -> None:
    _ilerleme_dosyasi().write_text(
        json.dumps(
            {"sure": sure, "ayet": ayet, "tamamlanan_video": video_sayisi},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )


# ------------------------------------------------------------------ API
# Ayet sunucusu gecici olarak cevap vermezse denemeler arasi beklemeler (sn).
# Toplam ~6 dakika: kisa kesintilerde o gunun videolari kaybolmasin.
AYET_BEKLEMELERI = [5, 15, 30, 60, 120, 120]


def _istek(yol: str, deneme: int = len(AYET_BEKLEMELERI) + 1) -> Dict[str, Any]:
    import requests

    son_hata = None
    for i in range(1, deneme + 1):
        try:
            c = requests.get(f"{TEMEL_URL}{yol}", timeout=60)
            if c.status_code == 200:
                veri = c.json()
                if veri.get("code") == 200:
                    return veri["data"]
                raise AyetHatasi(f"API hatasi: {veri.get('status')}")
            son_hata = f"HTTP {c.status_code}"
        except Exception as e:                          # noqa: BLE001
            son_hata = str(e)[:80]
        if i < deneme:
            bekle = AYET_BEKLEMELERI[min(i - 1, len(AYET_BEKLEMELERI) - 1)]
            logger.uyari(
                f"Ayet sunucusu cevap vermedi ({son_hata}). "
                f"{bekle} sn sonra tekrar denenecek ({i}/{deneme - 1})..."
            )
            time.sleep(bekle)

    raise AyetHatasi(f"Ayet metni alinamadi: {son_hata}")


def sure_listesi() -> List[Dict[str, Any]]:
    """114 surenin bilgisini dondurur (isim, ayet sayisi)."""
    onbellek = config.DATA_DIR / SURE_BILGISI_DOSYASI
    if onbellek.exists():
        try:
            return json.loads(onbellek.read_text(encoding="utf-8"))
        except Exception:
            pass

    veri = _istek("/surah")
    liste = [
        {
            "no": s["number"],
            "ad": s["name"],                       # Arapca ad
            "ad_tr": s["englishName"],             # latin harfli ad
            "ayet_sayisi": s["numberOfAyahs"],
        }
        for s in veri
    ]
    onbellek.write_text(
        json.dumps(liste, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return liste


def ayet_getir(sure_no: int, ayet_no: int) -> Dict[str, str]:
    """Tek bir ayetin Arapca metnini ve Turkce mealini dondurur."""
    arapca = _istek(f"/ayah/{sure_no}:{ayet_no}/{config.ARAPCA_KAYNAK}")
    turkce = _istek(f"/ayah/{sure_no}:{ayet_no}/{config.MEAL_KAYNAGI}")

    metin_ar = (arapca.get("text") or "").strip()
    metin_tr = (turkce.get("text") or "").strip()

    if not metin_ar or not metin_tr:
        raise AyetHatasi(f"{sure_no}:{ayet_no} icin metin bos geldi")

    return {
        "sure_no": sure_no,
        "ayet_no": ayet_no,
        "sure_adi": turkce_ad(sure_no, arapca.get("surah", {}).get("englishName", "")),
        "sure_adi_en": arapca.get("surah", {}).get("englishName", ""),
        "sure_adi_ar": arapca.get("surah", {}).get("name", ""),
        "arapca": metin_ar,
        "turkce": metin_tr,
        "sayfa": arapca.get("page"),
        "cuz": arapca.get("juz"),
    }


# ------------------------------------------------------------------ secim
def sonraki_ayetler() -> List[Dict[str, str]]:
    """Kaldigi yerden, hedef kelime sayisina ulasana kadar ayet toplar.

    Ayetler ASLA yarim birakilmaz: hedef asilsa bile son ayet tam alinir.
    Sure siniri da asilmaz (konu butunlugu bozulmasin).

    Ornek: hedef 50 kelime ise; 20 kelimelik ayetten sonra 25 kelimelik
    ayet eklenir (toplam 45), sonra 30 kelimelik ayet de eklenir (75) --
    cunku 45 hedefin altinda ve ayet bolunemez.
    """
    ilerleme = ilerleme_oku()
    sure_no, ayet_no = ilerleme["sure"], ilerleme["ayet"]

    sureler = {s["no"]: s for s in sure_listesi()}

    if sure_no > 114:
        logger.uyari("Kuran tamamlandi! Bastan basliyoruz.")
        sure_no, ayet_no = 1, 1

    sure = sureler[sure_no]

    # Sure bittiyse sonrakine gec
    if ayet_no > sure["ayet_sayisi"]:
        sure_no = sure_no + 1 if sure_no < 114 else 1
        ayet_no = 1
        sure = sureler[sure_no]

    hedef = config.HEDEF_KELIME
    tolerans = config.KELIME_TOLERANSI
    en_fazla_ayet = config.AYET_UST_SINIRI

    ayetler, toplam_kelime = [], 0
    sirada = ayet_no

    while sirada <= sure["ayet_sayisi"] and len(ayetler) < en_fazla_ayet:
        ayet = ayet_getir(sure_no, sirada)
        kelime = len(ayet["turkce"].split())

        # Elimizde ayet varsa ve hedefe ulastiysak dur
        if ayetler and toplam_kelime >= hedef:
            break

        # Bu ayeti eklersek hedefi tolerans kadarindan fazla asar mi?
        # Asiyorsa alma -- ama elimizde hic ayet yoksa mecburen al
        # (ayet bolunemez).
        if ayetler and toplam_kelime + kelime > hedef + tolerans:
            break

        ayetler.append(ayet)
        toplam_kelime += kelime
        sirada += 1
        time.sleep(0.4)          # API'yi yormayalim

    if not ayetler:              # olmamali ama guvenlik
        ayetler = [ayet_getir(sure_no, ayet_no)]
        toplam_kelime = len(ayetler[0]["turkce"].split())

    logger.bilgi(
        f"{len(ayetler)} ayet secildi, {toplam_kelime} kelime "
        f"(hedef {hedef})"
    )
    return ayetler


def _sonraki_konum(sure_no: int, son_ayet_no: int) -> tuple:
    """Verilen ayetten sonraki konum (sure sonunda bir sonraki sureye gecer)."""
    ayet_no = son_ayet_no + 1
    sureler = {s["no"]: s for s in sure_listesi()}
    if ayet_no > sureler[sure_no]["ayet_sayisi"]:
        sure_no += 1
        ayet_no = 1
        if sure_no > 114:
            sure_no = 1
    return sure_no, ayet_no


def ilerlemeyi_kaydet(ayetler: List[Dict[str, str]]) -> None:
    """Kullanilan ayetlerden sonrasina gec."""
    if not ayetler:
        return
    son = ayetler[-1]
    sure_no, ayet_no = _sonraki_konum(son["sure_no"], son["ayet_no"])
    onceki = ilerleme_oku()
    ilerleme_yaz(sure_no, ayet_no, onceki.get("tamamlanan_video", 0) + 1)


def konumu_atla(sure_no: int, son_ayet_no: int) -> None:
    """Ilerlemeyi verilen ayetin sonrasina alir (video sayaci artmaz).

    Kanalda zaten yuklu olan ayetleri tekrar uretmemek icin kullanilir.
    """
    yeni_sure, yeni_ayet = _sonraki_konum(sure_no, son_ayet_no)
    ilerleme_yaz(yeni_sure, yeni_ayet, ilerleme_oku().get("tamamlanan_video", 0))


# ------------------------------------------------------------------ yukleme isareti
ISARET_ONEKI = "ayet-"


def isaret(ayetler: List[Dict[str, str]]) -> str:
    """Videonun YouTube etiketine eklenen konum isareti: 'ayet-6-157-158'.

    Bununla kanalda hangi ayetlerin zaten yuklu oldugu anlasilir.
    """
    ilk, son = ayetler[0], ayetler[-1]
    return f"{ISARET_ONEKI}{ilk['sure_no']}-{ilk['ayet_no']}-{son['ayet_no']}"


def isaret_coz(etiket: str) -> Optional[tuple]:
    """'ayet-6-157-158' -> (6, 157, 158). Uymayan etiket icin None."""
    if not etiket.startswith(ISARET_ONEKI):
        return None
    try:
        sure, ilk, son = (int(x) for x in etiket[len(ISARET_ONEKI):].split("-"))
    except ValueError:
        return None
    return sure, ilk, son


def cakisan_son_ayet(ayetler: List[Dict[str, str]], isaretler: List[str]) -> Optional[int]:
    """Secilen ayetlerle cakisan yuklu videolar varsa en buyuk son ayet no'su."""
    if not ayetler:
        return None
    sure = ayetler[0]["sure_no"]
    ilk, son = ayetler[0]["ayet_no"], ayetler[-1]["ayet_no"]
    en_buyuk = None
    for e in isaretler:
        c = isaret_coz(e)
        if c and c[0] == sure and c[1] <= son and ilk <= c[2]:
            en_buyuk = c[2] if en_buyuk is None else max(en_buyuk, c[2])
    return en_buyuk


def konum_etiketi(ayetler: List[Dict[str, str]]) -> str:
    """Ekranin kosesinde gosterilecek etiket: 'Bakara 255' veya 'Bakara 1-3'."""
    if not ayetler:
        return ""
    ad = ayetler[0]["sure_adi"]
    ilk = ayetler[0]["ayet_no"]
    son = ayetler[-1]["ayet_no"]
    return f"{ad} {ilk}" if ilk == son else f"{ad} {ilk}-{son}"
