#!/usr/bin/env python3
# DocStrange (cloud) -> строгий JSON по таблице.
# Умеет: (1) работать без даунскейла (--max-pixels 0), (2) добирать "Шифр операций"
#       прямо с изображения (--codes-from-image) и маппить к колонкам.

from __future__ import annotations
from pathlib import Path
import argparse, io, json, os, re, sys, time, threading
from typing import List, Tuple
from bs4 import BeautifulSoup
import pandas as pd
from PIL import Image
from docstrange import DocumentExtractor

# --- опционально тянем OpenCV + Tesseract для кодов ---
import numpy as np
import cv2
import pytesseract as tess

# ---------------- нормализация «знаков» ----------------
def norm_mark(s: str) -> str:
    if s is None:
        return ""
    t = str(s).strip()
    t = t.replace(" ", "").strip("'\"`.,;:()[]{}")
    t = t.replace("C", "c").replace("С", "с")
    tl = t.lower()
    if re.search(r"с[мm]\.?п\.?1[0o]", tl): return "см.п.10"
    if re.search(r"с[мm]\.?п\.?5",   tl):   return "см.п.5"
    if "+" in t: return "+"
    if t in {"c","с"}: return "с"
    return "" if len(t) <= 3 else str(s).strip()

# ---------------- вспомогательные ----------------
def spinner(title: str, stop_event: threading.Event):
    symbols = "|/-\\"
    i = 0
    while not stop_event.is_set():
        sys.stdout.write(f"\r{title} {symbols[i % 4]}")
        sys.stdout.flush()
        time.sleep(0.1); i += 1
    sys.stdout.write("\r" + " " * (len(title) + 2) + "\r"); sys.stdout.flush()

def text_of(tag) -> str:
    if not tag: return ""
    return " ".join(tag.stripped_strings)

# ---- парсинг THEAD (rowspan/colspan) ----
def build_header_grid(thead) -> List[List[str]]:
    rows = thead.find_all("tr")
    last = rows[-1].find_all(["th","td"]) if rows else []
    total_cols = sum(int(c.get("colspan", 1)) for c in last) if last else 0
    if total_cols == 0:
        for r in rows:
            total_cols = max(total_cols, sum(int(c.get("colspan",1)) for c in r.find_all(["th","td"])))
    grid = [[""]*total_cols for _ in range(len(rows))]
    occ  = [[False]*total_cols for _ in range(len(rows))]
    for ri,tr in enumerate(rows):
        ci=0
        for cell in tr.find_all(["th","td"]):
            while ci<total_cols and occ[ri][ci]: ci+=1
            cs=int(cell.get("colspan",1) or 1); rs=int(cell.get("rowspan",1) or 1)
            txt=text_of(cell)
            for rr in range(ri, ri+rs):
                for cc in range(ci, ci+cs):
                    if rr<len(grid) and cc<total_cols:
                        grid[rr][cc]=txt; occ[rr][cc]=True
            ci+=cs
    return grid

def derive_columns_from_header(grid: List[List[str]], meta_cols: int = 4) -> List[dict]:
    if not grid: return []
    rows=len(grid); cols=len(grid[0])
    columns=[]
    for c in range(cols):
        parts=[]
        for r in range(rows):
            t=(grid[r][c] or "").strip()
            if t and (not parts or t!=parts[-1]): parts.append(t)
        full=" | ".join(parts)
        drop = "Технические требования" in full or "Technical requirements" in full
        # имя колонки
        name=""
        for t in parts:
            if "Code of procedures" in t: continue
            if "Контроль качества" in t or "Quality control" in t: continue
            if re.fullmatch(r"\d{3,}", t): continue
            if t: name=t
        columns.append({"name": name, "drop": drop})
    return columns[meta_cols:]  # отрезаем 4 левых метаколонки

# ---- парсинг TBODY ----
def parse_body_rows(tbody, meta_cols: int = 4) -> Tuple[List[str], List[List[str]]]:
    row_names=[]; right_rows=[]
    for tr in tbody.find_all("tr"):
        cells=tr.find_all(["td","th"])
        if not cells: continue
        texts=[text_of(c) for c in cells]
        if len(texts)<=meta_cols: continue
        left=" ".join(t.strip() for t in texts[:meta_cols] if t.strip())
        # пропуск служебных строк
        low=left.lower()
        if low.startswith("code of procedures") or left.startswith("Шифр операций"):
            continue
        right=texts[meta_cols:]
        # срежем хвостовые пустые артефакты
        while right and not (right[-1] or "").strip():
            right.pop()
        row_names.append(left or f"ROW_{len(row_names):03d}")
        right_rows.append(right)
    return row_names, right_rows

# ---------------- извлечение "Шифр операций" с изображения ----------------
def _binarize(gray):
    gray = cv2.GaussianBlur(gray, (3,3), 0)
    return cv2.adaptiveThreshold(~gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                 cv2.THRESH_BINARY, 21, -5)

def _extract_lines(bin_img):
    H,W=bin_img.shape
    kx=max(25, W//90); ky=max(25, H//55)
    hk=cv2.getStructuringElement(cv2.MORPH_RECT,(kx,1))
    vk=cv2.getStructuringElement(cv2.MORPH_RECT,(1,ky))
    horiz=cv2.dilate(cv2.erode(bin_img,hk,1),hk,1)
    vert =cv2.dilate(cv2.erode(bin_img,vk,1),vk,1)
    return horiz,vert

def _edges_from_lines(h,v):
    proj_h = np.sum(h>0, axis=1)
    proj_v = np.sum(v>0, axis=0)
    thr_h=max(10,0.5*np.max(proj_h)); thr_v=max(10,0.5*np.max(proj_v))
    def cluster(sig,thr,min_gap):
        idx=np.where(sig>thr)[0]; 
        if len(idx)==0: return []
        groups=[]; cur=[idx[0]]
        for i in idx[1:]:
            if i-cur[-1]<=4: cur.append(i)
            else: groups.append(cur); cur=[i]
        groups.append(cur); 
        return [int(np.mean(g)) for g in groups]
    y=cluster(proj_h,thr_h,4); x=cluster(proj_v,thr_v,4)
    H=h.shape[0]; W=v.shape[1]
    y=sorted(set([0]+y+[H-1])); x=sorted(set([0]+x+[W-1]))
    return y,x

def _tess_num(img):
    # только цифры 0-9
    cfg="--oem 1 --psm 7 -l eng -c tessedit_char_whitelist=0123456789"
    arr=cv2.medianBlur(img,3)
    txt=tess.image_to_string(arr, config=cfg).strip().replace("\f","")
    return re.sub(r"[^\d]", "", txt)

def extract_codes_from_image(img_path: str, meta_cols: int, skip_last_col: bool=True) -> List[str]:
    """Возвращает список кодов по колонкам (после meta_cols), считанных с полосы 'Шифр операций'."""
    im = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)
    if im is None: return []
    # контраст
    cla=cv2.createCLAHE(3.0,(8,8)); g=cla.apply(im)
    bin_img=_binarize(g)
    horiz, vert = _extract_lines(bin_img)
    y_edges, x_edges = _edges_from_lines(horiz, vert)
    if len(x_edges)<(meta_cols+3):  # мало колонок — нечего делать
        return []

    # найдём «лучшую» полоску с цифрами над первой строкой данных
    # перебираем промежутки между соседними горизонтальными линиями в верхней 1/2
    H,W = im.shape
    best=None; best_cnt=-1
    for k in range(1, len(y_edges)-1):
        y0,y1=y_edges[k], y_edges[k+1]
        if y1<=H*0.2 or y0>=H*0.65:  # в верхней половине, но ближе к середине
            continue
        band=im[y0:y1, :]
        # оценка: сколько 3-значных токенов по всей полосе
        txt = tess.image_to_string(band, config="--oem 1 --psm 6 -l eng -c tessedit_char_whitelist=0123456789")
        cnt = len(re.findall(r"\b\d{3}\b", txt))
        if cnt>best_cnt:
            best_cnt=cnt; best=(y0,y1)

    if best is None:
        return []

    y0,y1=best
    # читаем по колонкам
    start = meta_cols
    end   = len(x_edges)-1 - (1 if skip_last_col else 0)
    codes=[]
    for j in range(start, end):
        x0, x1 = x_edges[j], x_edges[j+1]
        crop = im[max(0,y0-2):min(H,y1+2), max(0,x0+2):min(W,x1-2)]
        code = _tess_num(crop)
        codes.append(code or "")
    return codes

# ---------------- сборка JSON ----------------
def assemble_json(columns_from_html: List[dict],
                  row_names: List[str],
                  right_rows: List[List[str]],
                  codes: List[str]) -> List[dict]:
    # отбрасываем drop-колонки (Тех. требования) и выравниваем длины
    cols=[c for c in columns_from_html if not c.get("drop")]
    max_cols=min(len(cols), max((len(r) for r in right_rows), default=0))
    cols=cols[:max_cols]

    result=[]
    for j,col in enumerate(cols):
        name=col.get("name","").strip()
        code=codes[j] if (j<len(codes) and codes[j]) else ""
        rows_out=[]
        for i,rname in enumerate(row_names):
            val = right_rows[i][j] if (j<len(right_rows[i])) else ""
            rows_out.append({"row": rname, "value": norm_mark(val)})
        result.append({"code": code, "name": name, "rows": rows_out})
    return result

# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser("DocStrange Cloud -> строгий JSON (с 'Шифр операций' с картинки)")
    ap.add_argument("--input", "-i", default="table.jpg", help="входной файл (изображение/PDF)")
    ap.add_argument("--out", "-o", default="table.json", help="выходной JSON")
    ap.add_argument("--api-key", default=None, help="API-ключ Nanonets; иначе DOCSTRANGE_API_KEY")
    ap.add_argument("--meta-cols", type=int, default=4, help="сколько левых колонок составляют имя строки")
    ap.add_argument("--max-pixels", type=int, default=0, help="0 = не сжимать; >0 = даунскейл до W*H<=max_pixels (ускоряет аплоад)")
    ap.add_argument("--save-html", default="", help="сохранить сырой HTML DocStrange (опц.)")
    ap.add_argument("--codes-from-image", action="store_true", help="читать 'Шифр операций' с исходного изображения")
    args = ap.parse_args()

    api_key = args.api_key or os.getenv("DOCSTRANGE_API_KEY")
    if not api_key:
        raise SystemExit("Нет API-ключа: передай --api-key или выставь DOCSTRANGE_API_KEY.")

    # без даунскейла по умолчанию; оставил опцию на случай огромных файлов
    inp_path = args.input
    if args.max_pixels and args.max_pixels>0:
        try:
            im = Image.open(args.input).convert("RGB"); W,H=im.size
            if W*H > args.max_pixels:
                import math
                s = math.sqrt(args.max_pixels/(W*H))
                im = im.resize((int(W*s), int(H*s)), Image.LANCZOS)
                tmp = Path(args.input).with_suffix(".downsized.jpg")
                im.save(tmp, quality=90); inp_path = str(tmp)
                print(f"⚙️  Downscale: {args.input} -> {inp_path}")
        except Exception:
            pass

    extractor = DocumentExtractor(api_key=api_key)
    stop=threading.Event()
    th=threading.Thread(target=spinner, args=("⏳ DocStrange: инференс…", stop), daemon=True)
    th.start()
    try:
        res = extractor.extract(inp_path)
    finally:
        stop.set(); th.join(); print("✅ Инференс завершён")

    html = res.extract_html() or ""
    if args.save_html:
        Path(args.save_html).write_text(html, encoding="utf-8")

    soup = BeautifulSoup(html, "html.parser")
    out_all=[]
    for tbl in soup.find_all("table"):
        thead = tbl.find("thead")
        tbody = tbl.find("tbody") or tbl
        if not thead or not tbody:
            continue
        grid = build_header_grid(thead)
        columns = derive_columns_from_header(grid, meta_cols=args.meta_cols)
        row_names, right_rows = parse_body_rows(tbody, meta_cols=args.meta_cols)

        # добираем коды с исходного изображения при необходимости
        codes=[]
        if args.codes_from_image:
            codes = extract_codes_from_image(args.input, meta_cols=args.meta_cols, skip_last_col=True)

        table_json = assemble_json(columns, row_names, right_rows, codes)
        out_all.extend(table_json)

    Path(args.out).write_text(json.dumps(out_all, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK -> {args.out} (columns: {len(out_all)})")

if __name__ == "__main__":
    main()
