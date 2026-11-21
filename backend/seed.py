"""Seed 30 everyday kirana products with Hindi/Hinglish/English aliases.

GST rates follow the GST 2.0 slabs effective 22 Sep 2025 (0% / 5% / 18% / 40%).
They are best-effort for a demo: confirm with your CA before real billing.
"""
from .config import ts
from .db import get_conn, init_db

# sku, name, aliases, category, unit, measure, measure_qty, loose, price(incl GST), gst%, hsn, stock
PRODUCTS = [
    ("ATTA", "Chakki Fresh Atta (packed)", "atta,aata,gehu ka atta,gehun ka atta,gehu atta,chakki atta,wheat flour,flour", "", "kg", "kg", 1, 1, 48, 5, "1101", 100),
    ("RICE-BAS", "Basmati Rice", "chawal,chaval,basmati,basmati chawal,rice", "", "kg", "kg", 1, 1, 110, 5, "1006", 50),
    ("DAL-TOOR", "Toor Dal", "toor dal,tur dal,toor daal,arhar dal,arhar,tuvar dal,pigeon pea", "dal", "kg", "kg", 1, 1, 160, 5, "0713", 40),
    ("DAL-MOONG", "Moong Dal", "moong dal,mung dal,moong daal,moong,green gram", "dal", "kg", "kg", 1, 1, 130, 5, "0713", 30),
    ("SUGAR", "Sugar (Cheeni)", "cheeni,chini,shakkar,sugar", "", "kg", "kg", 1, 1, 46, 5, "1701", 60),
    ("SALT", "Tata Salt 1kg", "namak,salt,tata namak,tata salt", "", "packet", "kg", 1, 0, 28, 0, "2501", 40),
    ("OIL-MUSTARD", "Fortune Kachi Ghani Mustard Oil 1L", "sarson ka tel,sarso ka tel,sarson tel,sarso tel,mustard oil,kachi ghani", "oil", "bottle", "l", 1, 0, 185, 5, "1514", 25),
    ("OIL-SUN", "Fortune Sunflower Oil 1L", "sunflower oil,refined oil,refined tel,refined,sunflower", "oil", "bottle", "l", 1, 0, 165, 5, "1512", 25),
    ("BUTTER", "Amul Butter 100g", "amul butter,amul ka makkhan,amul makkhan,makkhan,makhan,butter", "", "packet", "kg", 0.1, 0, 62, 5, "0405", 30),
    ("GHEE", "Amul Ghee 1L", "ghee,desi ghee,amul ghee,ghi", "", "tin", "l", 1, 0, 650, 5, "0405", 15),
    ("MILK", "Amul Taaza Milk 500ml", "doodh,dudh,milk,amul doodh,amul taaza,taaza", "", "pouch", "l", 0.5, 0, 28, 0, "0401", 50),
    ("PANEER", "Amul Paneer 200g", "paneer,panir", "", "packet", "kg", 0.2, 0, 95, 0, "0406", 20),
    ("MAGGI", "Maggi Masala Noodles 70g", "maggi,maggie,magi,maggi noodles,noodles", "", "packet", "", 0, 0, 15, 5, "1902", 100),
    ("BIS-PARLEG", "Parle-G Biscuit", "parle g,parle-g,parleg,parle ji,parle", "biscuit", "packet", "", 0, 0, 10, 5, "1905", 80),
    ("BIS-GOODDAY", "Britannia Good Day Cashew", "good day,goodday,britannia good day", "biscuit", "packet", "", 0, 0, 30, 5, "1905", 40),
    ("BIS-MARIE", "Britannia Marie Gold", "marie gold,marie,mari gold", "biscuit", "packet", "", 0, 0, 30, 5, "1905", 40),
    ("BREAD", "Britannia Bread 400g", "bread,double roti,bred", "", "packet", "", 0, 0, 45, 0, "1905", 20),
    ("TEA", "Tata Tea Premium 250g", "chai patti,chaipatti,chai ki patti,tata tea,chai,tea", "", "packet", "kg", 0.25, 0, 150, 5, "0902", 30),
    ("COFFEE", "Nescafe Classic 50g", "nescafe,coffee,kaafi,kofi", "", "jar", "", 0, 0, 190, 5, "2101", 15),
    ("HALDI", "Everest Haldi Powder 100g", "haldi,haldi powder,turmeric", "", "packet", "kg", 0.1, 0, 38, 5, "0910", 30),
    ("MIRCH", "Everest Lal Mirch Powder 100g", "lal mirch,lal mirchi,mirchi powder,mirch powder,red chilli,chilli powder,mirch,mirchi", "", "packet", "kg", 0.1, 0, 50, 5, "0904", 30),
    ("BESAN", "Besan 500g", "besan,gram flour,chane ka atta,chana atta", "", "packet", "kg", 0.5, 0, 60, 5, "1106", 25),
    ("POHA", "Poha 500g", "poha,chivda,chiwda,flattened rice", "", "packet", "kg", 0.5, 0, 45, 5, "1904", 25),
    ("EGGS", "Eggs (per piece)", "ande,anda,andey,anday,egg,eggs", "", "piece", "", 0, 0, 7, 0, "0407", 120),
    ("SOAP", "Lux Soap 100g", "lux,sabun,soap,nahane ka sabun,lux sabun", "", "piece", "", 0, 0, 38, 5, "3401", 50),
    ("SURF", "Surf Excel 1kg", "surf excel,surf,detergent,washing powder,kapde dhone ka powder", "", "packet", "kg", 1, 0, 140, 18, "3402", 25),
    ("TOOTHPASTE", "Colgate Strong Teeth 200g", "colgate,toothpaste,tooth paste,manjan", "", "tube", "", 0, 0, 110, 5, "3306", 30),
    ("COKE", "Coca-Cola 750ml", "coca cola,coca-cola,coke,cold drink,thanda", "", "bottle", "", 0, 0, 40, 40, "2202", 30),
    ("CHIPS", "Lay's Classic Salted 50g", "lays,lay's,lays chips,chips,wafers", "", "packet", "", 0, 0, 20, 5, "2005", 40),
    ("CHOCOLATE", "Cadbury Dairy Milk 50g", "dairy milk,dairymilk,cadbury,chocolate", "", "bar", "", 0, 0, 50, 5, "1806", 40),
]


def seed(reset: bool = False) -> int:
    init_db()
    with get_conn() as conn:
        if reset:
            for t in ("payments", "orders", "approvals", "confirmations", "messages",
                      "processed_messages", "events", "summaries", "customers", "products"):
                conn.execute(f"DELETE FROM {t}")
        for p in PRODUCTS:
            conn.execute(
                """INSERT INTO products(sku,name,aliases,category,unit,measure,measure_qty,loose,price,gst_rate,hsn,stock,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(sku) DO NOTHING""",
                (*p, ts()),
            )
        return conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
