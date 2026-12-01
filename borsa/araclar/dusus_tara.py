#!/usr/bin/env python3
"""Borsa Tahtası: BIST 100 hisselerini tarar, son 1 yılın zirvesinden %30 ve daha fazla düşmüş olanları listeler.

Kullanım:
  dusus_tara.py <çıktı.json>     listeyi JSON dosyasına yazar, ekrana kısa bir özet basar

Veri Borsa MCP sunucusundan gelir (uygulamanın kullandığı kaynakla aynı). Zirve, bedelsiz ve bölünmeye göre düzeltilmiş
1 yıllık fiyat geçmişinin en yüksek fiyatıdır; kaynağın "52 hafta zirvesi" alanı kullanılmaz, çünkü bazı hisselerde
düzeltilmemiş geliyor. Çağrılar tek tek yapılır (kaynak aynı anda çok isteği kaldırmıyor), hata verenler bir kez daha denenir.

Çıktı: {"dususKapsam", "dususSayi", "dususler": [{sembol, fiyat, zirve, dusus, rsi, fk, pddd}], "eksik": [...]}
"""
import json
import os
import subprocess
import sys
import time

KAYNAK = "https://borsa.surucu.dev/mcp"
KLASOR = os.path.dirname(os.path.abspath(__file__))
ENDEKS = "XU100"
ESIK = 30.0
ONBELLEK = os.path.expanduser("~/.config/borsa-tahtasi/xu100.json")   # tarama yanıt vermezse son bilinen hisse listesi


def cagir(arac, girdi, sure=45):
    """Bir MCP aracını çağırır, yanıtın metnini döndürür. Hata olursa None."""
    govde = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": arac, "arguments": girdi}})
    try:
        c = subprocess.run(
            ["curl", "-sS", "-m", str(sure), "-X", "POST", KAYNAK, "-H", "Content-Type: application/json",
             "-H", "Accept: application/json, text/event-stream", "--data-binary", "@-"],
            input=govde.encode("utf-8"), capture_output=True, timeout=sure + 10)
    except subprocess.TimeoutExpired:
        return None
    if c.returncode != 0:
        return None
    metin = c.stdout.decode("utf-8", "replace")
    veri = None
    for satir in metin.splitlines():            # yanıt düz JSON ya da "data: {...}" satırı olarak gelir
        s = satir[5:].strip() if satir.startswith("data:") else satir.strip()
        if s.startswith("{"):
            try:
                veri = json.loads(s)
            except ValueError:
                continue
    if not veri or "result" not in veri or veri["result"].get("isError"):
        return None
    return "\n".join(b.get("text", "") for b in veri["result"].get("content", []) if b.get("type") == "text")


def dene(arac, girdi):
    for bekle in (0, 6, 25):
        if bekle:
            time.sleep(bekle)
        m = cagir(arac, girdi)
        if m:
            return m
    return None


def tablo(metin):
    """Yanıttaki ilk tsv bloğunu satır sözlüklerine çevirir."""
    if not metin or "```tsv" not in metin:
        return []
    blok = metin.split("```tsv", 1)[1].split("```", 1)[0].strip("\n").split("\n")
    bas = blok[0].split("\t")
    return [dict(zip(bas, s.split("\t"))) for s in blok[1:] if s.strip()]


def sayi(v):
    try:
        x = float(v)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def parcala(liste, n):
    return [liste[i:i + n] for i in range(0, len(liste), n)]


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    # 1. Endeksteki hisseler ve günlük RSI
    rsi, semboller = {}, []
    for r in tablo(dene("scan_stocks", {"index": ENDEKS, "condition": "RSI > 0", "timeframe": "1d"})):
        s = (r.get("symbol") or "").upper()
        if s.isalnum() and 2 <= len(s) <= 6:
            semboller.append(s)
            rsi[s] = sayi(r.get("rsi"))
    if len(semboller) >= 50:
        try:
            os.makedirs(os.path.dirname(ONBELLEK), exist_ok=True)
            with open(ONBELLEK, "w", encoding="utf-8") as f:
                json.dump(semboller, f)
        except OSError:
            pass
    else:
        try:
            with open(ONBELLEK, encoding="utf-8") as f:
                semboller = [s for s in json.load(f) if isinstance(s, str)]
        except (OSError, ValueError):
            semboller = []
    if not semboller:
        raise SystemExit("HATA: endeks hisseleri alınamadı.")

    # 2. Düzeltilmiş 1 yıllık geçmiş: zirve (en yüksek fiyat) ve son kapanış
    bulunan, eksik, ardisik = {}, [], 0
    for grup in parcala(semboller, 5):
        if ardisik >= 3:                       # kaynak art arda üç grupta yanıt vermedi: kalanlar beklenmez
            eksik.extend(grup)
            continue
        satirlar = tablo(dene("get_historical_data", {"symbol": grup, "market": "bist", "period": "1y"}))
        ardisik = 0 if satirlar else ardisik + 1
        gelen = set()
        for r in satirlar:
            s = (r.get("symbol") or "").upper()
            try:
                barlar = json.loads(r.get("data") or "[]")
            except ValueError:
                barlar = []
            yuksek = [sayi(b.get("high")) or sayi(b.get("close")) for b in barlar if isinstance(b, dict)]
            yuksek = [x for x in yuksek if x]
            son = sayi(barlar[-1].get("close")) if barlar and isinstance(barlar[-1], dict) else None
            if s in grup and len(yuksek) >= 6 and son:
                bulunan[s] = (son, max(max(yuksek), son))
                gelen.add(s)
        eksik.extend(s for s in grup if s not in gelen)
        time.sleep(1)

    liste = []
    for s, (son, zirve) in bulunan.items():
        d = (1 - son / zirve) * 100
        if d >= ESIK:
            liste.append({"sembol": s, "fiyat": round(son, 4), "zirve": round(zirve, 4), "dusus": round(d, 1), "rsi": rsi.get(s)})
    liste.sort(key=lambda x: -x["dusus"])

    # 3. Listedekiler için F/K ve PD/DD (alınamazsa boş kalır)
    for grup in parcala([x["sembol"] for x in liste], 10):
        for r in tablo(dene("get_quote", {"symbol": grup, "market": "bist"})):
            s = (r.get("symbol") or "").upper()
            for x in liste:
                if x["sembol"] == s:
                    x["fk"], x["pddd"] = sayi(r.get("pe_ratio")), sayi(r.get("pb_ratio"))
        time.sleep(1)

    cikti = {"dususKapsam": "BIST 100", "dususSayi": len(bulunan), "dususler": liste, "eksik": eksik}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(cikti, f, ensure_ascii=False)
    print("taranan %d, eksik %d, %%35 ve üzeri %d, %%30 ile %%35 arası %d" % (
        len(bulunan), len(eksik), sum(1 for x in liste if x["dusus"] >= 35), sum(1 for x in liste if x["dusus"] < 35)))


if __name__ == "__main__":
    main()
