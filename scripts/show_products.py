"""Seed the catalog (if empty) and print products with stock.  python scripts/show_products.py [--reset]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.db import all_products  # noqa: E402
from backend.seed import seed  # noqa: E402

n = seed(reset="--reset" in sys.argv)
print(f"{'SKU':<12} {'Product':<38} {'HSN':<5} {'GST':>4} {'Price':>7} {'Stock':>7} unit")
for p in all_products():
    print(f"{p['sku']:<12} {p['name']:<38} {p['hsn']:<5} {p['gst_rate']:>3g}% {p['price']:>7.2f} {p['stock']:>7g} {p['unit']}")
print(f"\n{n} products")
