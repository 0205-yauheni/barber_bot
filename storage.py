import json
import os

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "barber_data.json"

DEFAULT_DATA = {
    "prices": {
        "Мужская стрижка": {"price": 30, "duration": 60},
        "Моделирование бороды": {"price": 20, "duration": 30},
        "Комплекс: стрижка + борода": {"price": 45, "duration": 90},
        "Комплекс «Отец и сын»": {"price": 55, "duration": 90},
        "Детская стрижка": {"price": 30, "duration": 60}
    },
    "schedule": {
        "Пятница (11.12)": ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00"]
    },
    "bookings": {},  # Записи клиентов по дням
    "clients": {}    # <-- НОВОЕ: база постоянных клиентов {"user_id": "Имя +375..."}
}


def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Автоматически добавляем недостающие разделы в старый JSON-файл
            if "bookings" not in data:
                data["bookings"] = {}
            if "clients" not in data:
                data["clients"] = {}
            return data
    save_data(DEFAULT_DATA)
    return DEFAULT_DATA


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def time_to_min(t_str: str) -> int:
    h, m = map(int, t_str.split(":"))
    return h * 60 + m


def min_to_time(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def generate_half_hour_slots(start_hour: int, end_hour: int) -> list[str]:
    return [min_to_time(m) for m in range(start_hour * 60, end_hour * 60, 30)]


def get_available_slots(day_slots: list[str], duration: int) -> list[str]:
    needed_blocks = (duration + 29) // 30  # Округляем вверх до 30-минутных блоков (50 мин = 2 блока)
    slots_set = set(day_slots)
    return [
        t for t in day_slots
        if all(min_to_time(time_to_min(t) + i * 30) in slots_set for i in range(needed_blocks))
    ]