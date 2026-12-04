import urllib.request
import urllib.parse
import json
from pathlib import Path

dest = Path("data/public_plant_images")
dest.mkdir(parents=True, exist_ok=True)

base_api = "https://api.github.com/repos/pratikkayal/PlantDoc-Dataset/contents/test/Soyabean%20leaf"
req = urllib.request.Request(base_api, headers={"User-Agent": "Mozilla/5.0"})
files = json.loads(urllib.request.urlopen(req).read().decode())

for f in files[:4]:
    if f["type"] == "file":
        encoded_name = urllib.parse.quote(f["name"])
        raw_url = f"https://raw.githubusercontent.com/pratikkayal/PlantDoc-Dataset/master/test/Soyabean%20leaf/{encoded_name}"
        out_file = dest / f"plantdoc_soybean_{f['name']}"
        urllib.request.urlretrieve(raw_url, out_file)
        print("Downloaded:", out_file)