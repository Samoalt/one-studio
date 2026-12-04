"""A synthetic bill of quantities of any size (invented descriptions; the layout of the QS engine's own synthetic fixture),
for the large-workbook tests: payable lines only, priced against the ladder library."""
import fitz

DESCS = [("15mm thick render to walls internally", "SM"), ("Prepare and apply three coats emulsion paint to plastered walls", "SM"),
         ("Steel casement window overall size 1200 x 1500mm", "No"), ("50mm diameter x 3mm CHS handrail", "LM"),
         ("100mm thick floor slab", "SM"), ("Ditto 20mm thick to columns", "SM")]
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"


def make(n: int) -> bytes:
    d = fitz.open()
    k = page = 0
    while k < n:
        p = d.new_page(width=595, height=842)
        page += 1
        for x, w in ((40, "ITEM"), (120, "DESCRIPTION"), (380, "QTY"), (420, "UNIT"), (465, "RATE"), (520, "AMOUNT")):
            p.insert_text((x, 49), w, fontsize=9, fontname="helv")
        p.insert_text((80, 79), f"ELEMENT {page}: FINISHES", fontsize=9, fontname="hebo")
        y, i = 99, 0
        while i < 38 and k < n:
            if i % len(LETTERS) == 0 and i:
                p.insert_text((80, y), f"Section {page}.{i}:", fontsize=9, fontname="hebo")
                y += 18
            desc, unit = DESCS[k % len(DESCS)]
            p.insert_text((45, y), LETTERS[i % len(LETTERS)], fontsize=9, fontname="helv")
            p.insert_text((80, y), f"{desc} - zone {k}", fontsize=9, fontname="helv")
            p.insert_text((380, y), str(10 + k % 50), fontsize=9, fontname="helv")
            p.insert_text((420, y), unit, fontsize=9, fontname="helv")
            y += 18
            k += 1
            i += 1
        p.insert_text((80, y + 18), "Carried to collection", fontsize=9, fontname="helv")
    return d.tobytes()
