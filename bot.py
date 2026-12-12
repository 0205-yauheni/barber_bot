import os  # Для чтения переменных окружения на сервере Bothost
import asyncio  # Библиотека для асинхронной работы
from aiogram import Bot, Dispatcher, F  # Бот, Диспетчер и Фильтр текста (F)
from aiogram.filters import CommandStart  # Фильтр для команды /start
from aiogram.types import (
    Message, CallbackQuery,               # Сообщения и нажатия на инлайн-кнопки
    ReplyKeyboardMarkup, KeyboardButton,  # Нижняя клавиатура и её кнопки
    InlineKeyboardMarkup, InlineKeyboardButton  # Кнопки под сообщением в чате
)
from aiogram.fsm.context import FSMContext  # «Блокнот» для запоминания ответов по шагам
from aiogram.fsm.state import State, StatesGroup  # Инструменты для создания шагов анкеты
from storage import (  # Подключаем функции работы с базой из storage.py
    load_data, save_data,
    time_to_min, min_to_time,
    generate_half_hour_slots, get_available_slots
)

# ================= НАСТРОЙКИ БОТА (БЕРЁТ ИЗ СЕРВЕРА ИЛИ ИЗ config.py) =================
try:
    from config import TOKEN, BARBER_ID
except ImportError:
    TOKEN = os.getenv("TOKEN") or os.getenv("BOT_TOKEN")
    BARBER_ID = int(os.getenv("BARBER_ID", "636499482"))

dp = Dispatcher()  # Диспетчер — распределяет входящие события по нужным функциям


# ================= УМНЫЙ ПЕРЕВОД ВРЕМЕНИ В МИНУТЫ =================
# Понимает любой ввод от Влада: "90", "1:20", "1:30", "1.5" и переводит в минуты
def parse_duration_to_minutes(text: str) -> int | None:
    text = text.strip().replace(",", ".")
    # Вариант 1: ввели просто минуты (например, "0", "50" или "90")
    if text.isdigit():
        val = int(text)
        return val if 0 <= val <= 300 else None
    # Вариант 2: ввели через двоеточие (например, "1:20" или "1:30")
    if ":" in text:
        parts = text.split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            val = int(parts[0]) * 60 + int(parts[1])
            return val if 0 <= val <= 300 else None
    # Вариант 3: ввели дробью в часах (например, "1.5" часа = 90 минут)
    try:
        hours = float(text)
        val = round(hours * 60)
        return val if 0 <= val <= 300 else None
    except ValueError:
        return None


# ================= ОПИСАНИЕ ШАГОВ АНКЕТЫ (FSM) =================
class Booking(StatesGroup):  # Шаги для записи клиента
    service = State()  # Шаг 1: выбор услуги
    day = State()      # Шаг 2: выбор дня
    time = State()     # Шаг 3: выбор времени
    phone = State()    # Шаг 4: ввод имени и телефона


class AdminState(StatesGroup):  # Шаги для админки Влада
    add_day = State()           # Ждём название дня/даты (например, "Сб 12.12")
    add_slots = State()         # Ждём интервал часов (например, "10-19")
    service_name = State()      # Ждём название новой услуги
    service_price = State()     # Ждём цену услуги в BYN
    service_duration = State()  # Ждём длительность услуги (90, 1:20, 1:30, 1.5...)


# ================= ФУНКЦИИ СОЗДАНИЯ КНОПОК =================

# Главное меню внизу экрана
def get_main_kb(user_id: int) -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton(text='📅 Записаться'), KeyboardButton(text='❌ Моя запись')],
        [KeyboardButton(text='✂️ Услуги и прайс'), KeyboardButton(text='📸 Портфолио')],
        [KeyboardButton(text='📍 Контакты и адрес')]
    ]
    if user_id == BARBER_ID:  # Если зашёл Влад — добавляем ему 4-й ряд с кнопками управления
        buttons.append([
            KeyboardButton(text='📋 Расписание записей'),
            KeyboardButton(text='🛠 Админ-панель')
        ])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


# Меню услуг (показываем только основные услуги, где время > 0)
def get_services_kb() -> ReplyKeyboardMarkup:
    data = load_data()
    buttons = [
        [KeyboardButton(text=f"{name} ({info['price']} BYN • {info['duration']} мин)")]
        for name, info in data["prices"].items()
        if info["duration"] > 0
    ]
    buttons.append([KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


# Инлайн-кнопки со свободными днями (показывает только дни, где хватает времени под услугу)
def get_days_kb(duration: int) -> InlineKeyboardMarkup:
    data = load_data()
    raw_btns = [
        InlineKeyboardButton(text=f"📆 {day}", callback_data=f"day:{day}")
        for day, slots in data["schedule"].items()
        if get_available_slots(slots, duration)
    ]
    # Раскладываем дни сеткой по 2 кнопки в ряд
    buttons = [raw_btns[i:i + 2] for i in range(0, len(raw_btns), 2)]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# Инлайн-кнопки со свободными часами (сетка по 3 кнопки в ряд + кнопка "Назад")
def get_slots_kb(day: str, duration: int) -> InlineKeyboardMarkup:
    data = load_data()
    raw_slots = data["schedule"].get(day, [])
    valid_slots = get_available_slots(raw_slots, duration)

    raw_btns = [
        InlineKeyboardButton(text=f"🕒 {t}", callback_data=f"slot:{day}:{t}")
        for t in valid_slots
    ]
    # Нарезаем плоский список на ряды по 3 кнопки
    buttons = [raw_btns[i:i + 3] for i in range(0, len(raw_btns), 3)]
    buttons.append([InlineKeyboardButton(text="⬅️ Назад к выбору дня", callback_data="back_to_days")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)
# ================= ОБЫЧНЫЕ КОМАНДЫ И КНОПКИ МЕНЮ =================

# Реакция на команду /start (приветствие менять тут)
@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        f'Привет, {message.from_user.first_name}! Добро пожаловать к барберу Владиславу Волосевичу ✂️',
        reply_markup=get_main_kb(message.from_user.id)
    )


# Реакция на кнопку "❌ Отмена" на любом этапе
@dp.message(F.text == "❌ Отмена")
async def cancel_action(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено. Возвращаемся в меню 👇", reply_markup=get_main_kb(message.from_user.id))


# Показываем прайс-лист из barber_data.json
@dp.message(F.text == '✂️ Услуги и прайс')
async def show_price(message: Message):
    data = load_data()
    lines = ["✂️ <b>Актуальный прайс-лист:</b>\n"] + [
        f"• {name} — <b>{info['price']} BYN</b> ({info['duration']} мин)"
        if info['duration'] > 0 else f"• {name} — <b>{info['price']} BYN</b>"
        for name, info in data["prices"].items()
    ]
    await message.answer("\n".join(lines), parse_mode="HTML")


# Кнопка "📸 Портфолио" — ссылка на работы мастера
@dp.message(F.text == '📸 Портфолио')
async def show_portfolio(message: Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔥 Смотреть работы в Instagram", url="https://www.instagram.com/vel.brb/")
    ]])
    await message.answer(
        "📸 <b>Примеры стрижек и оформления бороды:</b>\n\n"
        "Актуальные работы, фейды и отзывы клиентов можно посмотреть в профиле @vel.brb 👇",
        reply_markup=kb,
        parse_mode="HTML"
    )


# Показываем адрес и телефон (менять тут)
@dp.message(F.text == '📍 Контакты и адрес')
async def show_contacts(message: Message):
    await message.answer(
        "📍 Адрес: Минская обл., г. Слуцк, ул. Социалистическая 144 "
        "(Вход справа от Копеечки, 2-й этаж)\n"
        "📞 Телефон: +375 (25) 903-08-64\n"
        "📸 Instagram: @vel.brb\n\n"
        "<i>Разработка бота: @jensheny</i>",
        parse_mode="HTML"
    )


# ================= ПРОСМОТР И ОТМЕНА ЗАПИСИ САМИМ КЛИЕНТОМ =================

@dp.message(F.text == "❌ Моя запись")
async def my_bookings_menu(message: Message):
    data = load_data()
    user_id = message.from_user.id
    found_bookings = []

    for day, items in data.get("bookings", {}).items():
        for b in items:
            if b["client_id"] == user_id:
                found_bookings.append((day, b))

    if not found_bookings:
        await message.answer("У вас пока нет активных записей. Нажмите «📅 Записаться», чтобы выбрать время!")
        return

    days_list = list(data["bookings"].keys())
    for day, b in found_bookings:
        day_idx = days_list.index(day)
        cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🗑 Отменить эту запись", callback_data=f"cl_cancel|{day_idx}|{b['time']}")
        ]])
        await message.answer(
            f"📌 <b>Ваша запись:</b>\n"
            f"📆 <b>День:</b> {day}\n"
            f"🕒 <b>Время:</b> {b['time']}–{b['end_time']}\n"
            f"✂️ <b>Услуга:</b> {b['service']}\n"
            f"📊 <b>Статус:</b> {b['status']}",
            reply_markup=cancel_kb,
            parse_mode="HTML"
        )


@dp.callback_query(F.data.startswith("cl_cancel|"))
async def process_client_cancel(callback: CallbackQuery, bot: Bot):
    _, day_idx_str, time_slot = callback.data.split("|")
    day_idx = int(day_idx_str)
    data = load_data()

    days_list = list(data.get("bookings", {}).keys())
    if day_idx >= len(days_list):
        await callback.answer("Запись уже неактуальна.", show_alert=True)
        return

    day = days_list[day_idx]
    user_id = callback.from_user.id
    target_booking = None

    for b in data["bookings"].get(day, []):
        if b["time"] == time_slot and b["client_id"] == user_id:
            target_booking = b
            break

    if not target_booking:
        await callback.answer("Запись не найдена.", show_alert=True)
        return

    # Возвращаем все 30-минутные блоки услуги обратно в свободное расписание
    duration = time_to_min(target_booking["end_time"]) - time_to_min(target_booking["time"])
    start_m = time_to_min(time_slot)
    restored_slots = [min_to_time(start_m + i * 30) for i in range((duration + 29) // 30)]

    current_slots = set(data["schedule"].setdefault(day, []))
    current_slots.update(restored_slots)
    data["schedule"][day] = sorted(current_slots, key=time_to_min)

    data["bookings"][day] = [
        b for b in data["bookings"][day]
        if not (b["time"] == time_slot and b["client_id"] == user_id)
    ]
    save_data(data)

    await callback.message.edit_text(
        f"❌ Ваша запись на <b>{day} в {time_slot}</b> отменена. Окно снова свободно.",
        parse_mode="HTML"
    )
    await bot.send_message(
        BARBER_ID,
        f"⚠️ <b>Клиент отменил запись!</b>\n📆 {day} в {time_slot}\n👤 {target_booking['client']}\nОкно автоматически вернулось в расписание.",
        parse_mode="HTML"
    )
    await callback.answer()
# ================= ПОШАГОВАЯ ЗАПИСЬ КЛИЕНТА =================

# Шаг 1: Клиент нажал "📅 Записаться" -> показываем кнопки с услугами
@dp.message(F.text == "📅 Записаться")
async def start_booking(message: Message, state: FSMContext):
    await state.set_state(Booking.service)
    await message.answer("Выберите нужную услугу 👇", reply_markup=get_services_kb())


# Шаг 2: Клиент выбрал услугу -> предлагаем доп. услуги (0 мин) или сразу показываем дни
@dp.message(Booking.service)
async def process_service(message: Message, state: FSMContext):
    data = load_data()
    matched_durations = [
        info["duration"] for name, info in data["prices"].items()
        if message.text.startswith(name) and info["duration"] > 0
    ]
    if not matched_durations:
        await message.answer("Пожалуйста, выберите услугу с помощью кнопок ниже 👇")
        return

    chosen_duration = matched_durations[0]
    days_kb = get_days_kb(chosen_duration)

    if not days_kb.inline_keyboard:
        await message.answer(
            "😔 Под эту услугу свободных окон нужной длительности пока нет. Попробуйте выбрать другой день или позвоните мастеру!",
            reply_markup=get_main_kb(message.from_user.id)
        )
        await state.clear()
        return

    await state.update_data(service=message.text, duration=chosen_duration)

    # Ищем в прайсе доп. услуги на 0 минут (например, Воск или Укладка)
    addons = [
        (idx, name, info["price"])
        for idx, (name, info) in enumerate(data["prices"].items())
        if info["duration"] == 0
    ]

    if addons:
        addon_btns = [
            [InlineKeyboardButton(text=f"➕ {name} (+{price} BYN)", callback_data=f"addon|{idx}")]
            for idx, name, price in addons
        ]
        addon_btns.append([InlineKeyboardButton(text="➡️ Нет, перейти к выбору дня", callback_data="addon|none")])
        await state.set_state(Booking.day)
        await message.answer(
            "Хотите добавить дополнительную услугу к стрижке? 👇",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=addon_btns)
        )
    else:
        await state.set_state(Booking.day)
        await message.answer("Отлично! Теперь выберите удобный день 👇", reply_markup=days_kb)


# Обработка выбора дополнительной услуги (Воск и т.д.)
@dp.callback_query(Booking.day, F.data.startswith("addon|"))
async def process_addon(callback: CallbackQuery, state: FSMContext):
    choice = callback.data.split("|")[1]
    user_data = await state.get_data()
    service_text = user_data["service"]
    duration = user_data["duration"]

    if choice != "none":
        idx = int(choice)
        data = load_data()
        services = list(data.get("prices", {}).items())
        if idx < len(services):
            addon_name, addon_info = services[idx]
            service_text = f"{service_text} + {addon_name} ({addon_info['price']} BYN)"
            await state.update_data(service=service_text)

    await callback.message.edit_text(
        f"Выбрано: <b>{service_text}</b>\nТеперь выберите удобный день 👇",
        reply_markup=get_days_kb(duration),
        parse_mode="HTML"
    )
    await callback.answer()


# Шаг 3: Клиент нажал на день -> показываем сетку свободного времени
@dp.callback_query(Booking.day, F.data.startswith("day:"))
async def process_day(callback: CallbackQuery, state: FSMContext):
    day = callback.data.split(":", 1)[1]
    user_data = await state.get_data()
    duration = user_data["duration"]

    await state.update_data(day=day)
    await state.set_state(Booking.time)
    await callback.message.edit_text(
        f"Выбран день: <b>{day}</b>\nВыберите свободное время 👇",
        reply_markup=get_slots_kb(day, duration),
        parse_mode="HTML"
    )
    await callback.answer()


# Возврат назад к выбору дня, если не подошло время
@dp.callback_query(Booking.time, F.data == "back_to_days")
async def process_back_to_days(callback: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    await state.set_state(Booking.day)
    await callback.message.edit_text(
        "Выберите удобный день 👇",
        reply_markup=get_days_kb(user_data["duration"])
    )
    await callback.answer()

# Шаг 4: Клиент выбрал время -> проверяем, записывался ли он раньше (автозаполнение контакта)
@dp.callback_query(Booking.time, F.data.startswith("slot:"))
async def process_slot(callback: CallbackQuery, state: FSMContext):
    _, day, time_slot = callback.data.split(":", 2)
    await state.update_data(time=time_slot)
    await state.set_state(Booking.phone)

    data = load_data()
    saved_contact = data.get("clients", {}).get(str(callback.from_user.id))

    await callback.message.edit_text(
        f"Выбрано: <b>{day} в {time_slot}</b>",
        parse_mode="HTML"
    )

    # Если клиент уже был у Влада — предлагаем кнопку с его прошлым именем и телефоном
    if saved_contact:
        contact_kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text=saved_contact)],
                [KeyboardButton(text="❌ Отмена")]
            ],
            resize_keyboard=True
        )
        await callback.message.answer(
            "Нажмите кнопку ниже, чтобы использовать сохранённые данные, или напишите новые <b>имя и телефон</b> 👇",
            reply_markup=contact_kb,
            parse_mode="HTML"
        )
    else:
        await callback.message.answer(
            "Теперь напишите ваше <b>имя и номер телефона</b> 👇",
            parse_mode="HTML"
        )
    await callback.answer()


# Шаг 5 (Финал): Клиент ввёл телефон -> проверяем, не заняли ли окно, сохраняем и шлём заявку Владу
@dp.message(Booking.phone)
async def process_phone(message: Message, state: FSMContext, bot: Bot):
    user_data = await state.get_data()
    day = user_data["day"]
    time_slot = user_data["time"]
    service = user_data["service"]
    duration = user_data["duration"]

    start_m = time_to_min(time_slot)
    slots_to_book = {min_to_time(start_m + i * 30) for i in range((duration + 29) // 30)}

    data = load_data()

    # ЗАЩИТА: проверяем, что все нужные слоты всё ещё свободны (никто не опередил за эти секунды)
    available_now = set(data.get("schedule", {}).get(day, []))
    if not slots_to_book.issubset(available_now):
        await message.answer(
            "😔 Упс! Пока вы вводили данные, это время уже успели занять. Выберите другое окно 👇",
            reply_markup=get_main_kb(message.from_user.id)
        )
        await state.clear()
        return

    # Запоминаем контакт клиента (если это не сам Влад записывает клиента вручную)
    if message.from_user.id != BARBER_ID:
        data["clients"][str(message.from_user.id)] = message.text.strip()

    if day in data["schedule"]:
        data["schedule"][day] = [s for s in data["schedule"][day] if s not in slots_to_book]

    day_bookings = data["bookings"].setdefault(day, [])
    day_bookings.append({
        "time": time_slot,
        "end_time": min_to_time(start_m + duration),
        "service": service,
        "client": message.text.strip(),
        "client_id": message.from_user.id,
        "status": "⏳ Ожидает"
    })
    day_bookings.sort(key=lambda b: time_to_min(b["time"]))
    save_data(data)

    days_list = list(data["bookings"].keys())
    day_idx = days_list.index(day)

    approve_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"ans|ok|{message.from_user.id}|{day_idx}|{time_slot}|{duration}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ans|no|{message.from_user.id}|{day_idx}|{time_slot}|{duration}")
    ]])

    order_text = (
        f"🔥 <b>Новая заявка на стрижку!</b>\n\n"
        f"✂️ <b>Услуга:</b> {service}\n"
        f"📆 <b>День:</b> {day}\n"
        f"🕒 <b>Время:</b> {time_slot} – {min_to_time(start_m + duration)}\n"
        f"👤 <b>Клиент:</b> {message.text.strip()}\n"
        f"🔗 <b>Профиль:</b> @{message.from_user.username or 'без username'}"
    )

    await bot.send_message(BARBER_ID, order_text, reply_markup=approve_kb, parse_mode="HTML")
    await message.answer(
        "✅ Заявка отправлена барберу Владиславу! Ожидайте подтверждения в этом чате.",
        reply_markup=get_main_kb(message.from_user.id)
    )
    await state.clear()


# ================= МОДЕРАЦИЯ ЗАЯВОК МАСТЕРОМ =================

@dp.callback_query(F.data.startswith("ans|"))
async def process_barber_decision(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id != BARBER_ID:
        await callback.answer("Эта кнопка только для мастера!", show_alert=True)
        return

    _, decision, client_id_str, day_idx_str, time_slot, duration_str = callback.data.split("|")
    client_id = int(client_id_str)
    day_idx = int(day_idx_str)
    duration = int(duration_str)

    data = load_data()
    days_list = list(data.get("bookings", {}).keys())
    if day_idx >= len(days_list):
        await callback.answer("Этот день уже удалён из базы.", show_alert=True)
        return
    day = days_list[day_idx]

    if decision == "ok":
        for b in data["bookings"].get(day, []):
            if b["time"] == time_slot and b["client_id"] == client_id:
                b["status"] = "✅ Подтверждено"
                break
        save_data(data)

        await callback.message.edit_text(
            callback.message.text + "\n\n<b>Статус: ✅ Запись подтверждена</b>",
            parse_mode="HTML"
        )
        await bot.send_message(
            client_id,
            f"✅ Владислав подтвердил вашу запись на <b>{day} в {time_slot}</b>! Ждём вас по адресу: ул. Социалистическая 144.",
            parse_mode="HTML"
        )
    else:
        # ИСПРАВЛЕНО: используем (duration + 29) // 30, чтобы не терялся слот при услугах на 45/50/80 мин
        start_m = time_to_min(time_slot)
        restored_slots = [min_to_time(start_m + i * 30) for i in range((duration + 29) // 30)]

        current_slots = set(data["schedule"].setdefault(day, []))
        current_slots.update(restored_slots)
        data["schedule"][day] = sorted(current_slots, key=time_to_min)

        data["bookings"][day] = [
            b for b in data["bookings"].get(day, [])
            if not (b["time"] == time_slot and b["client_id"] == client_id)
        ]
        save_data(data)

        await callback.message.edit_text(
            callback.message.text + "\n\n<b>Статус: ❌ Отклонено (слоты возвращены)</b>",
            parse_mode="HTML"
        )
        await bot.send_message(
            client_id,
            f"😔 К сожалению, запись на <b>{day} в {time_slot}</b> отклонена мастером. Попробуйте выбрать другое время.",
            parse_mode="HTML"
        )
    await callback.answer()
# ================= ПАНЕЛЬ МАСТЕРА: РАСПИСАНИЕ И АДМИНКА =================

# Кнопка "📋 Расписание записей" — выводит мастеру всех записавшихся клиентов по дням
@dp.message(F.text == "📋 Расписание записей", F.from_user.id == BARBER_ID)
async def show_barber_bookings(message: Message):
    data = load_data()
    bookings = data.get("bookings", {})

    active_days = {day: items for day, items in bookings.items() if items}
    if not active_days:
        await message.answer("📭 Пока активных записей нет.")
        return

    lines = ["📋 <b>Журнал записей клиентов:</b>\n"]
    for day, items in active_days.items():
        lines.append(f"📆 <b>{day}</b>")
        for b in items:
            lines.append(
                f"  🕒 {b['time']}–{b['end_time']} | {b['service']}\n"
                f"      👤 {b['client']} ({b['status']})"
            )
        lines.append("")

    await message.answer("\n".join(lines), parse_mode="HTML")


# Кнопка "🛠 Админ-панель" — главное меню управления для Влада
@dp.message(F.text == "🛠 Админ-панель", F.from_user.id == BARBER_ID)
async def open_admin_panel(message: Message):
    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить рабочий день", callback_data="adm:add_day")],
        [InlineKeyboardButton(text="⏰ Закрыть слот (обед / перерыв)", callback_data="adm:toggle_slot_menu")],
        [InlineKeyboardButton(text="🗑 Удалить день из расписания", callback_data="adm:del_day_menu")],
        [InlineKeyboardButton(text="✂️ Добавить / изменить услугу", callback_data="adm:edit_srv")],
        [InlineKeyboardButton(text="❌ Удалить услугу из прайса", callback_data="adm:del_srv_menu")]
    ])
    await message.answer(
        "🛠 <b>Панель управления барбера:</b>\nВыберите действие 👇",
        reply_markup=admin_kb,
        parse_mode="HTML"
    )


# --- 1. ДОБАВЛЕНИЕ РАБОЧЕГО ДНЯ ---
@dp.callback_query(F.data == "adm:add_day")
async def admin_add_day_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != BARBER_ID:
        return
    await state.set_state(AdminState.add_day)
    await callback.message.answer(
        "Введите день/дату, на который нужно открыть запись (например: <b>Сб 12.12</b>):",
        parse_mode="HTML",
        reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="❌ Отмена")]], resize_keyboard=True)
    )
    await callback.answer()


@dp.message(AdminState.add_day, F.from_user.id == BARBER_ID)
async def admin_add_day_process(message: Message, state: FSMContext):
    await state.update_data(new_day=message.text.strip())
    await state.set_state(AdminState.add_slots)
    await message.answer("Теперь введите рабочие часы через дефис (например: <b>10-19</b>):", parse_mode="HTML")


@dp.message(AdminState.add_slots, F.from_user.id == BARBER_ID)
async def admin_add_slots_process(message: Message, state: FSMContext):
    try:
        # Убираем ":00", если Влад ввёл "10:00-19:00" вместо "10-19"
        clean_text = message.text.strip().replace(":00", "")
        start_h, end_h = map(int, clean_text.split("-"))
        if not (0 <= start_h < end_h <= 24):
            raise ValueError
    except ValueError:
        await message.answer("❌ Неверный формат. Введите часы работы через дефис, например: <b>10-19</b>", parse_mode="HTML")
        return

    user_data = await state.get_data()
    new_day = user_data["new_day"]
    slots = generate_half_hour_slots(start_h, end_h)

    data = load_data()
    data["schedule"][new_day] = slots
    save_data(data)

    await state.clear()
    await message.answer(
        f"✅ Окна на <b>{new_day}</b> с {start_h:02d}:00 до {end_h:02d}:00 добавлены ({len(slots)} слотов по 30 мин).",
        parse_mode="HTML",
        reply_markup=get_main_kb(message.from_user.id)
    )


# --- 2. ЗАКРЫТИЕ ОТДЕЛЬНОГО СЛОТА (ПЕРЕРЫВ НА ОБЕД ИЛИ ЛИЧНЫЕ ДЕЛА) ---
@dp.callback_query(F.data == "adm:toggle_slot_menu")
async def admin_toggle_slot_days(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    data = load_data()
    days = list(data.get("schedule", {}).keys())
    if not days:
        await callback.answer("Сначала добавьте хотя бы один рабочий день.", show_alert=True)
        return

    buttons = [
        [InlineKeyboardButton(text=f"📆 {day}", callback_data=f"ts_day|{idx}")]
        for idx, day in enumerate(days)
    ]
    await callback.message.edit_text(
        "Выберите день, в котором нужно закрыть конкретный слот:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("ts_day|"))
async def admin_toggle_slot_list(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    day_idx = int(callback.data.split("|")[1])
    data = load_data()
    days = list(data.get("schedule", {}).keys())
    if day_idx >= len(days):
        await callback.answer("День не найден.", show_alert=True)
        return

    day = days[day_idx]
    free_slots = data["schedule"].get(day, [])
    if not free_slots:
        await callback.message.edit_text(f"На <b>{day}</b> свободных слотов больше нет.", parse_mode="HTML")
        await callback.answer()
        return

    raw_btns = [
        InlineKeyboardButton(text=f"❌ {t}", callback_data=f"ts_off|{day_idx}|{t}")
        for t in free_slots
    ]
    buttons = [raw_btns[i:i + 3] for i in range(0, len(raw_btns), 3)]
    await callback.message.edit_text(
        f"📆 <b>{day}</b> — нажмите на свободное время, чтобы закрыть его (например, на обед):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("ts_off|"))
async def admin_toggle_slot_off(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    _, day_idx_str, slot_to_close = callback.data.split("|")
    day_idx = int(day_idx_str)

    data = load_data()
    days = list(data.get("schedule", {}).keys())
    if day_idx >= len(days):
        await callback.answer("День не найден.", show_alert=True)
        return

    day = days[day_idx]
    if slot_to_close in data["schedule"].get(day, []):
        data["schedule"][day].remove(slot_to_close)
        save_data(data)

    free_slots = data["schedule"].get(day, [])
    if not free_slots:
        await callback.message.edit_text(f"✅ Слот <b>{slot_to_close}</b> закрыт. Свободных окон на {day} больше нет.", parse_mode="HTML")
        await callback.answer()
        return

    raw_btns = [
        InlineKeyboardButton(text=f"❌ {t}", callback_data=f"ts_off|{day_idx}|{t}")
        for t in free_slots
    ]
    buttons = [raw_btns[i:i + 3] for i in range(0, len(raw_btns), 3)]
    await callback.message.edit_text(
        f"✅ Слот <b>{slot_to_close}</b> закрыт!\n📆 <b>{day}</b> — выберите следующий слот или закройте меню:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer(f"Слот {slot_to_close} закрыт")


# --- 3. УДАЛЕНИЕ ПРОШЕДШЕГО / НЕАКТУАЛЬНОГО ДНЯ ---
@dp.callback_query(F.data == "adm:del_day_menu")
async def admin_del_day_menu(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    data = load_data()
    days = list(data.get("schedule", {}).keys())
    if not days:
        await callback.answer("В расписании нет дней для удаления.", show_alert=True)
        return

    buttons = [
        [InlineKeyboardButton(text=f"🗑 {day}", callback_data=f"del_day|{idx}")]
        for idx, day in enumerate(days)
    ]
    await callback.message.edit_text(
        "Выберите день, который нужно удалить (удалятся и свободные окна, и записи на этот день):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("del_day|"))
async def admin_del_day_confirm(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    idx = int(callback.data.split("|")[1])
    data = load_data()
    days = list(data.get("schedule", {}).keys())

    if idx < len(days):
        day_to_remove = days[idx]
        data["schedule"].pop(day_to_remove, None)
        data["bookings"].pop(day_to_remove, None)
        save_data(data)
        await callback.message.edit_text(
            f"✅ День <b>{day_to_remove}</b> полностью удалён из расписания и журнала.",
            parse_mode="HTML"
        )
    await callback.answer()


# --- 4. ДОБАВЛЕНИЕ / ИЗМЕНЕНИЕ УСЛУГИ (ЦЕНА И ДЛИТЕЛЬНОСТЬ) ---
@dp.callback_query(F.data == "adm:edit_srv")
async def admin_edit_service_start(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    data = load_data()
    services = list(data.get("prices", {}).keys())

    buttons = [
        [InlineKeyboardButton(text=f"✏️ {srv}", callback_data=f"ed_srv|{idx}")]
        for idx, srv in enumerate(services)
    ]
    buttons.append([InlineKeyboardButton(text="➕ Добавить новую услугу", callback_data="ed_srv|new")])

    await callback.message.edit_text(
        "Выберите услугу для изменения цены/времени или добавьте новую 👇",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("ed_srv|"))
async def admin_edit_service_choice(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != BARBER_ID:
        return
    choice = callback.data.split("|")[1]

    if choice == "new":
        await state.set_state(AdminState.service_name)
        await callback.message.answer(
            "Введите <b>название новой услуги</b>:",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="❌ Отмена")]], resize_keyboard=True)
        )
    else:
        idx = int(choice)
        data = load_data()
        services = list(data.get("prices", {}).keys())
        if idx >= len(services):
            await callback.answer("Услуга не найдена.", show_alert=True)
            return

        srv_name = services[idx]
        await state.update_data(srv_name=srv_name)
        await state.set_state(AdminState.service_price)
        await callback.message.answer(
            f"Выбрана услуга: <b>{srv_name}</b>\nВведите новую <b>стоимость в BYN</b> (просто число, например: 45):",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="❌ Отмена")]], resize_keyboard=True)
        )
    await callback.answer()

@dp.message(AdminState.service_name, F.from_user.id == BARBER_ID)
async def admin_service_name_process(message: Message, state: FSMContext):
    await state.update_data(srv_name=message.text.strip())
    await state.set_state(AdminState.service_price)
    await message.answer("Введите <b>стоимость услуги в BYN</b> (просто число, например: 45):", parse_mode="HTML")

@dp.message(AdminState.service_price, F.from_user.id == BARBER_ID)
async def admin_service_price_process(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❌ Введите цену целым числом, например: 45", parse_mode="HTML")
        return
    await state.update_data(srv_price=int(message.text.strip()))
    await state.set_state(AdminState.service_duration)
    await message.answer(
        "Теперь введите <b>длительность услуги</b>:\n\n"
        "• В минутах: например <b>60</b> или <b>80</b>\n"
        "• В часах: например <b>1:20</b> или <b>1:30</b>\n"
        "• Введите <b>0</b> — если услуга без отдельного времени (например, <i>воск</i> или <i>укладка</i>, чтобы не занимать слоты в расписании)",
        parse_mode="HTML"
    )

@dp.message(AdminState.service_duration, F.from_user.id == BARBER_ID)
async def admin_service_duration_process(message: Message, state: FSMContext):
    duration = parse_duration_to_minutes(message.text)
    if duration is None:
        await message.answer(
            "❌ Не понял время. Введите в минутах (<b>50</b>, <b>90</b>), в часах (<b>1:20</b>, <b>1:30</b>) или <b>0</b> (если услуга без времени):",
            parse_mode="HTML"
        )
        return

    user_data = await state.get_data()
    name = user_data["srv_name"]
    price = user_data["srv_price"]

    data = load_data()
    data["prices"][name] = {"price": price, "duration": duration}
    save_data(data)

    await state.clear()
    time_info = f" ({duration} мин)" if duration > 0 else " (без привязки ко времени)"
    await message.answer(
        f"✅ Услуга сохранена в прайс:\n✂️ <b>{name}</b> — {price} BYN{time_info}",
        parse_mode="HTML",
        reply_markup=get_main_kb(message.from_user.id)
    )

# --- 5. УДАЛЕНИЕ УСЛУГИ ИЗ ПРАЙСА ---
@dp.callback_query(F.data == "adm:del_srv_menu")
async def admin_del_srv_menu(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    data = load_data()
    services = list(data.get("prices", {}).keys())
    if not services:
        await callback.answer("Прайс-лист пуст.", show_alert=True)
        return

    buttons = [
        [InlineKeyboardButton(text=f"🗑 {srv}", callback_data=f"del_srv|{idx}")]
        for idx, srv in enumerate(services)
    ]
    await callback.message.edit_text(
        "Выберите услугу, которую нужно удалить из прайса:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("del_srv|"))
async def admin_del_srv_confirm(callback: CallbackQuery):
    if callback.from_user.id != BARBER_ID:
        return
    idx = int(callback.data.split("|")[1])
    data = load_data()
    services = list(data.get("prices", {}).keys())

    if idx < len(services):
        srv_to_remove = services[idx]
        data["prices"].pop(srv_to_remove, None)
        save_data(data)
        await callback.message.edit_text(
            f"✅ Услуга <b>{srv_to_remove}</b> удалена из прайс-листа.",
            parse_mode="HTML"
        )
    await callback.answer()

# ================= ЗАПУСК БОТА =================
async def main():
    bot = Bot(token=TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот барбера Владислава запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())