import asyncio
import logging
import os
import random
import time
from datetime import datetime, timedelta
from typing import Optional

import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (
    BotCommand, BotCommandScopeChat,
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import clans
import pvp
from durak import router as durak_router
from economy import BANK_BUTTON, CASINO_BUTTON, accrue_interest, init_economy, init_interest, router as economy_router
from games import router as games_router
from matches import init_matches

# ====================== НАСТРОЙКИ ======================
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = [7961384475]
DB_NAME = os.getenv("DB_PATH", "raiders.db")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
# Апдейты одного игрока обрабатываются по очереди: двойные нажатия не тратят деньги дважды
dp = Dispatcher(events_isolation=SimpleEventIsolation())
dp.include_routers(economy_router, games_router, durak_router, pvp.router, clans.router)
last_action = {}

# ====================== СОСТОЯНИЯ ======================
class BattleState(StatesGroup):
    fighting = State()

class Form(StatesGroup):
    marry_id = State()


# ====================== ДАННЫЕ ======================

LOCATIONS = {
    "wasteland": {"name": "Пустошь", "min_lvl": 1, "energy_cost": 5, "monsters": ["крыса", "мутант", "бандит", "бродяга", "дикая собака", "рад-таракан"]},
    "ruins": {"name": "Руины", "min_lvl": 5, "energy_cost": 8, "monsters": ["рейдер", "робот", "сталкер", "мародёр", "снайпер", "гуль"]},
    "factory": {"name": "Завод", "min_lvl": 11, "energy_cost": 11, "monsters": ["охранник", "киборг", "мутант-гигант", "техник", "сборщик"]},
    "swamp": {"name": "Радиоактивное болото", "min_lvl": 16, "energy_cost": 14, "monsters": ["болотный ужас", "ядовитый мутант", "клещ-гигант", "жаба-мутант"]},
    "cave": {"name": "Пещеры", "min_lvl": 20, "energy_cost": 16, "monsters": ["пещерный мутант", "паук-мутант", "троглодит", "летучая мышь"]},
    "bunker": {"name": "Глубинный бункер", "min_lvl": 24, "energy_cost": 18, "monsters": ["страж", "альфа-мутант", "тяжёлый робот", "экспериментальный"]},
    "city": {"name": "Мёртвый город", "min_lvl": 28, "energy_cost": 21, "monsters": ["сталкер-элитный", "робот-палач", "рейдер-лидер", "охотник"]},
    "military": {"name": "Военная база", "min_lvl": 33, "energy_cost": 24, "monsters": ["солдат-мутант", "танк-дрон", "коммандос", "тяжёлый пехотинец"]},
    "lab": {"name": "Секретная лаборатория", "min_lvl": 37, "energy_cost": 27, "monsters": ["подопытный", "генетик", "химера", "псионик"]},
    "vault": {"name": "Сердце Убежища", "min_lvl": 42, "energy_cost": 30, "monsters": ["древний", "прототип", "хранитель", "архитектор", "страж ядра"]},
    "crater": {"name": "Ядерный кратер", "min_lvl": 48, "energy_cost": 35, "monsters": ["рад-демон", "огненный мутант", "пепельный страж", "атомный ужас"]},
    "abyss": {"name": "Бездна", "min_lvl": 55, "energy_cost": 40, "monsters": ["тень", "пожиратель", "владыка бездны", "вечный"]},
}

MONSTERS = {
    "крыса": {"hp": 35, "atk": 6, "def": 1, "exp": 10, "gold": (8, 18)},
    "мутант": {"hp": 70, "atk": 14, "def": 4, "exp": 22, "gold": (15, 35)},
    "бандит": {"hp": 100, "atk": 20, "def": 6, "exp": 35, "gold": (25, 50)},
    "бродяга": {"hp": 85, "atk": 17, "def": 5, "exp": 28, "gold": (20, 42)},
    "дикая собака": {"hp": 55, "atk": 12, "def": 3, "exp": 18, "gold": (12, 28)},
    "рад-таракан": {"hp": 45, "atk": 9, "def": 2, "exp": 14, "gold": (10, 22)},
    "рейдер": {"hp": 170, "atk": 34, "def": 13, "exp": 68, "gold": (48, 95)},
    "робот": {"hp": 210, "atk": 40, "def": 24, "exp": 90, "gold": (65, 125)},
    "сталкер": {"hp": 250, "atk": 48, "def": 19, "exp": 115, "gold": (85, 155)},
    "мародёр": {"hp": 190, "atk": 43, "def": 16, "exp": 100, "gold": (75, 135)},
    "снайпер": {"hp": 160, "atk": 55, "def": 12, "exp": 110, "gold": (80, 145)},
    "гуль": {"hp": 200, "atk": 38, "def": 15, "exp": 95, "gold": (70, 130)},
    "охранник": {"hp": 340, "atk": 62, "def": 30, "exp": 175, "gold": (125, 210)},
    "киборг": {"hp": 430, "atk": 82, "def": 38, "exp": 220, "gold": (160, 270)},
    "мутант-гигант": {"hp": 580, "atk": 100, "def": 46, "exp": 310, "gold": (220, 370)},
    "техник": {"hp": 300, "atk": 55, "def": 27, "exp": 160, "gold": (115, 200)},
    "сборщик": {"hp": 280, "atk": 50, "def": 35, "exp": 150, "gold": (110, 190)},
    "болотный ужас": {"hp": 680, "atk": 105, "def": 48, "exp": 370, "gold": (270, 440)},
    "ядовитый мутант": {"hp": 520, "atk": 125, "def": 38, "exp": 340, "gold": (240, 390)},
    "клещ-гигант": {"hp": 460, "atk": 90, "def": 58, "exp": 290, "gold": (210, 360)},
    "жаба-мутант": {"hp": 500, "atk": 95, "def": 42, "exp": 300, "gold": (220, 370)},
    "пещерный мутант": {"hp": 750, "atk": 115, "def": 55, "exp": 400, "gold": (300, 480)},
    "паук-мутант": {"hp": 600, "atk": 130, "def": 40, "exp": 380, "gold": (280, 450)},
    "троглодит": {"hp": 820, "atk": 110, "def": 65, "exp": 420, "gold": (320, 500)},
    "летучая мышь": {"hp": 400, "atk": 100, "def": 25, "exp": 280, "gold": (200, 340)},
    "страж": {"hp": 880, "atk": 145, "def": 68, "exp": 500, "gold": (380, 620)},
    "альфа-мутант": {"hp": 1150, "atk": 180, "def": 78, "exp": 680, "gold": (480, 820)},
    "тяжёлый робот": {"hp": 1350, "atk": 165, "def": 98, "exp": 780, "gold": (560, 920)},
    "экспериментальный": {"hp": 1000, "atk": 170, "def": 70, "exp": 650, "gold": (450, 780)},
    "сталкер-элитный": {"hp": 1050, "atk": 195, "def": 72, "exp": 730, "gold": (530, 880)},
    "робот-палач": {"hp": 1550, "atk": 185, "def": 115, "exp": 920, "gold": (680, 1150)},
    "рейдер-лидер": {"hp": 1250, "atk": 205, "def": 88, "exp": 850, "gold": (620, 1050)},
    "охотник": {"hp": 1100, "atk": 215, "def": 65, "exp": 800, "gold": (580, 980)},
    "солдат-мутант": {"hp": 1400, "atk": 220, "def": 100, "exp": 950, "gold": (700, 1200)},
    "танк-дрон": {"hp": 1800, "atk": 200, "def": 140, "exp": 1100, "gold": (850, 1400)},
    "коммандос": {"hp": 1300, "atk": 240, "def": 90, "exp": 1000, "gold": (750, 1300)},
    "тяжёлый пехотинец": {"hp": 1600, "atk": 210, "def": 120, "exp": 1050, "gold": (800, 1350)},
    "подопытный": {"hp": 1700, "atk": 250, "def": 110, "exp": 1200, "gold": (900, 1500)},
    "генетик": {"hp": 1500, "atk": 270, "def": 95, "exp": 1150, "gold": (850, 1450)},
    "химера": {"hp": 2200, "atk": 260, "def": 130, "exp": 1400, "gold": (1050, 1700)},
    "псионик": {"hp": 1400, "atk": 300, "def": 80, "exp": 1300, "gold": (950, 1600)},
    "древний": {"hp": 2100, "atk": 255, "def": 115, "exp": 1450, "gold": (1050, 1750)},
    "прототип": {"hp": 1900, "atk": 235, "def": 105, "exp": 1300, "gold": (950, 1550)},
    "хранитель": {"hp": 2900, "atk": 310, "def": 135, "exp": 2100, "gold": (1550, 2500)},
    "архитектор": {"hp": 3600, "atk": 350, "def": 155, "exp": 2700, "gold": (1900, 3100)},
    "страж ядра": {"hp": 4200, "atk": 380, "def": 170, "exp": 3200, "gold": (2300, 3800)},
    "рад-демон": {"hp": 4500, "atk": 400, "def": 180, "exp": 3500, "gold": (2600, 4200)},
    "огненный мутант": {"hp": 4000, "atk": 420, "def": 150, "exp": 3400, "gold": (2500, 4000)},
    "пепельный страж": {"hp": 5000, "atk": 390, "def": 200, "exp": 3800, "gold": (2800, 4600)},
    "атомный ужас": {"hp": 5500, "atk": 450, "def": 190, "exp": 4200, "gold": (3200, 5200)},
    "тень": {"hp": 4800, "atk": 480, "def": 160, "exp": 4000, "gold": (3000, 5000)},
    "пожиратель": {"hp": 6000, "atk": 460, "def": 220, "exp": 4800, "gold": (3600, 5800)},
    "владыка бездны": {"hp": 7500, "atk": 520, "def": 250, "exp": 6000, "gold": (4500, 7500)},
    "вечный": {"hp": 9000, "atk": 580, "def": 280, "exp": 7500, "gold": (5500, 9000)},
}

BOSSES = {
    "wasteland": [
        {"name": "Король крыс", "hp": 600, "atk": 55, "def": 25, "exp": 500, "gold": (400, 700), "energy": 16},
        {"name": "Гнилой медведь", "hp": 800, "atk": 70, "def": 35, "exp": 650, "gold": (480, 800), "energy": 19},
        {"name": "Стая радскорпионов", "hp": 900, "atk": 80, "def": 40, "exp": 750, "gold": (550, 900), "energy": 21},
        {"name": "Бешеный гуль-вожак", "hp": 750, "atk": 85, "def": 30, "exp": 620, "gold": (450, 780), "energy": 18},
        {"name": "Рад-волк Альфа", "hp": 850, "atk": 90, "def": 35, "exp": 700, "gold": (500, 850), "energy": 20},
    ],
    "ruins": [
        {"name": "Железный рейдер", "hp": 1500, "atk": 125, "def": 65, "exp": 1150, "gold": (900, 1500), "energy": 30},
        {"name": "Снайпер-призрак", "hp": 1200, "atk": 165, "def": 42, "exp": 1050, "gold": (800, 1400), "energy": 29},
        {"name": "Банда «Черепа»", "hp": 1800, "atk": 115, "def": 75, "exp": 1300, "gold": (1000, 1700), "energy": 32},
        {"name": "Робот-палач Мк.II", "hp": 1600, "atk": 150, "def": 90, "exp": 1250, "gold": (950, 1600), "energy": 31},
        {"name": "Мастер засад", "hp": 1400, "atk": 175, "def": 50, "exp": 1200, "gold": (900, 1550), "energy": 30},
    ],
    "factory": [
        {"name": "Директор завода", "hp": 2600, "atk": 190, "def": 95, "exp": 2400, "gold": (1700, 2800), "energy": 45},
        {"name": "Оверлорд-робот", "hp": 3200, "atk": 175, "def": 135, "exp": 2900, "gold": (2100, 3500), "energy": 50},
        {"name": "Механический титан", "hp": 3800, "atk": 210, "def": 150, "exp": 3400, "gold": (2500, 4100), "energy": 55},
        {"name": "Химический ужас", "hp": 3000, "atk": 220, "def": 85, "exp": 2700, "gold": (1900, 3300), "energy": 48},
        {"name": "Конвейерный демон", "hp": 3400, "atk": 200, "def": 140, "exp": 3100, "gold": (2300, 3800), "energy": 52},
    ],
    "swamp": [
        {"name": "Болотный король", "hp": 3000, "atk": 210, "def": 110, "exp": 2700, "gold": (2000, 3400), "energy": 48},
        {"name": "Ядовитая королева", "hp": 2800, "atk": 240, "def": 95, "exp": 2600, "gold": (1900, 3200), "energy": 47},
        {"name": "Древний крокодил", "hp": 3400, "atk": 195, "def": 125, "exp": 2900, "gold": (2200, 3600), "energy": 50},
        {"name": "Болотный колосс", "hp": 4000, "atk": 230, "def": 140, "exp": 3300, "gold": (2500, 4200), "energy": 55},
    ],
    "cave": [
        {"name": "Пещерный король", "hp": 3500, "atk": 230, "def": 120, "exp": 3000, "gold": (2300, 3800), "energy": 52},
        {"name": "Матка пауков", "hp": 3200, "atk": 250, "def": 100, "exp": 2900, "gold": (2200, 3700), "energy": 50},
        {"name": "Древний троглодит", "hp": 4200, "atk": 220, "def": 150, "exp": 3400, "gold": (2600, 4300), "energy": 58},
        {"name": "Страж глубин", "hp": 3800, "atk": 260, "def": 130, "exp": 3200, "gold": (2400, 4000), "energy": 55},
    ],
    "bunker": [
        {"name": "Прототип X-9", "hp": 4600, "atk": 290, "def": 155, "exp": 4400, "gold": (3400, 5300), "energy": 65},
        {"name": "Страж уровня 7", "hp": 5500, "atk": 275, "def": 185, "exp": 5200, "gold": (4000, 6200), "energy": 72},
        {"name": "Кибер-демон", "hp": 6000, "atk": 320, "def": 170, "exp": 5800, "gold": (4500, 7000), "energy": 80},
        {"name": "Мутировавший учёный", "hp": 4200, "atk": 310, "def": 125, "exp": 4700, "gold": (3600, 5700), "energy": 68},
        {"name": "Эксперимент Омега", "hp": 6500, "atk": 340, "def": 180, "exp": 6200, "gold": (4800, 7500), "energy": 85},
    ],
    "city": [
        {"name": "Владыка руин", "hp": 5200, "atk": 310, "def": 160, "exp": 4900, "gold": (3700, 6000), "energy": 70},
        {"name": "Тень города", "hp": 4600, "atk": 340, "def": 140, "exp": 4600, "gold": (3500, 5800), "energy": 68},
        {"name": "Клан «Чёрный дым»", "hp": 5800, "atk": 290, "def": 175, "exp": 5300, "gold": (4000, 6500), "energy": 75},
        {"name": "Крысиный король города", "hp": 5000, "atk": 300, "def": 150, "exp": 4800, "gold": (3600, 6000), "energy": 72},
    ],
    "military": [
        {"name": "Генерал-мутант", "hp": 6500, "atk": 350, "def": 185, "exp": 6100, "gold": (4800, 7800), "energy": 85},
        {"name": "Прототип «Гром»", "hp": 7500, "atk": 330, "def": 210, "exp": 6800, "gold": (5300, 8800), "energy": 90},
        {"name": "Элитный отряд", "hp": 7000, "atk": 370, "def": 165, "exp": 6500, "gold": (5000, 8400), "energy": 88},
        {"name": "Танковый командир", "hp": 8000, "atk": 360, "def": 220, "exp": 7200, "gold": (5600, 9200), "energy": 95},
    ],
    "lab": [
        {"name": "Главный генетик", "hp": 7200, "atk": 380, "def": 170, "exp": 7000, "gold": (5400, 8800), "energy": 92},
        {"name": "Химера Альфа", "hp": 8500, "atk": 400, "def": 200, "exp": 8000, "gold": (6200, 10000), "energy": 100},
        {"name": "Псионический ужас", "hp": 6800, "atk": 450, "def": 150, "exp": 7500, "gold": (5800, 9500), "energy": 98},
        {"name": "Создание 13", "hp": 9000, "atk": 420, "def": 220, "exp": 8500, "gold": (6500, 11000), "energy": 105},
    ],
    "vault": [
        {"name": "Хранитель Убежища", "hp": 8500, "atk": 460, "def": 230, "exp": 8500, "gold": (6500, 11000), "energy": 100},
        {"name": "Повелитель мутантов", "hp": 10000, "atk": 500, "def": 210, "exp": 10000, "gold": (7500, 13000), "energy": 110},
        {"name": "Архитектор", "hp": 13000, "atk": 560, "def": 280, "exp": 14000, "gold": (10000, 17000), "energy": 125},
        {"name": "Повелитель Убежища", "hp": 17000, "atk": 650, "def": 340, "exp": 20000, "gold": (15000, 25000), "energy": 155},
        {"name": "Истинный Страж", "hp": 22000, "atk": 720, "def": 400, "exp": 28000, "gold": (20000, 33000), "energy": 180},
    ],
    "crater": [
        {"name": "Атомный колосс", "hp": 18000, "atk": 700, "def": 350, "exp": 22000, "gold": (16000, 27000), "energy": 160},
        {"name": "Пепельный титан", "hp": 20000, "atk": 680, "def": 380, "exp": 25000, "gold": (18000, 30000), "energy": 170},
        {"name": "Ядерный демон", "hp": 25000, "atk": 750, "def": 320, "exp": 30000, "gold": (22000, 36000), "energy": 190},
    ],
    "abyss": [
        {"name": "Владыка Теней", "hp": 28000, "atk": 800, "def": 400, "exp": 35000, "gold": (25000, 42000), "energy": 200},
        {"name": "Пожиратель Миров", "hp": 35000, "atk": 900, "def": 450, "exp": 45000, "gold": (35000, 55000), "energy": 230},
        {"name": "Вечный Страж", "hp": 50000, "atk": 1000, "def": 500, "exp": 70000, "gold": (50000, 80000), "energy": 280},
    ],
}

SHOP = {
    # ===== ОРУЖИЕ (много) =====
    "rusty_knife": {"name": "Ржавый нож", "type": "weapon", "atk": 8, "price": 50, "desc": "+8 атк"},
    "pipe": {"name": "Труба", "type": "weapon", "atk": 15, "price": 150, "desc": "+15 атк"},
    "machete": {"name": "Мачете", "type": "weapon", "atk": 24, "price": 320, "desc": "+24 атк"},
    "baseball_bat": {"name": "Бита с гвоздями", "type": "weapon", "atk": 30, "price": 480, "desc": "+30 атк"},
    "crowbar": {"name": "Лом", "type": "weapon", "atk": 28, "price": 400, "desc": "+28 атк"},
    "switchblade": {"name": "Выкидной нож", "type": "weapon", "atk": 18, "price": 200, "desc": "+18 атк"},
    "tire_iron": {"name": "Монтировка", "type": "weapon", "atk": 22, "price": 280, "desc": "+22 атк"},
    "shotgun": {"name": "Обрез", "type": "weapon", "atk": 38, "price": 750, "desc": "+38 атк"},
    "hunting_rifle": {"name": "Охотничья винтовка", "type": "weapon", "atk": 46, "price": 1100, "desc": "+46 атк"},
    "assault_rifle": {"name": "Штурмовая винтовка", "type": "weapon", "atk": 55, "price": 1600, "desc": "+55 атк"},
    "smg": {"name": "ППШ", "type": "weapon", "atk": 42, "price": 900, "desc": "+42 атк"},
    "revolver": {"name": "Револьвер", "type": "weapon", "atk": 35, "price": 650, "desc": "+35 атк"},
    "laser_pistol": {"name": "Лазерный пистолет", "type": "weapon", "atk": 68, "price": 2600, "desc": "+68 атк"},
    "combat_shotgun": {"name": "Боевой дробовик", "type": "weapon", "atk": 78, "price": 3800, "desc": "+78 атк"},
    "plasma_pistol": {"name": "Плазменный пистолет", "type": "weapon", "atk": 88, "price": 5200, "desc": "+88 атк"},
    "sniper_rifle": {"name": "Снайперская винтовка", "type": "weapon", "atk": 95, "price": 6000, "desc": "+95 атк"},
    "plasma_rifle": {"name": "Плазменная винтовка", "type": "weapon", "atk": 105, "price": 7500, "desc": "+105 атк"},
    "gauss_rifle": {"name": "Винтовка Гаусса", "type": "weapon", "atk": 125, "price": 11000, "desc": "+125 атк"},
    "railway_rifle": {"name": "Рельсовая винтовка", "type": "weapon", "atk": 145, "price": 16000, "desc": "+145 атк"},
    "minigun": {"name": "Миниган", "type": "weapon", "atk": 170, "price": 23000, "desc": "+170 атк"},
    "plasma_caster": {"name": "Плазменный кастер", "type": "weapon", "atk": 195, "price": 32000, "desc": "+195 атк"},
    "gatling_laser": {"name": "Гатлинг-лазер", "type": "weapon", "atk": 220, "price": 45000, "desc": "+220 атк"},
    "fat_man": {"name": "Толстяк", "type": "weapon", "atk": 270, "price": 70000, "desc": "+270 атк"},
    "alien_blaster": {"name": "Чужой бластер", "type": "weapon", "atk": 320, "price": 110000, "desc": "+320 атк"},
    "nuka_launcher": {"name": "Ядерный гранатомёт", "type": "weapon", "atk": 400, "price": 200000, "desc": "+400 атк"},
    "laser_rifle": {"name": "Лазерная винтовка", "type": "weapon", "atk": 92, "price": 5800, "desc": "+92 атк"},
    "tesla_rifle": {"name": "Винтовка Тесла", "type": "weapon", "atk": 135, "price": 14000, "desc": "+135 атк"},
    "flamer": {"name": "Огнемёт", "type": "weapon", "atk": 110, "price": 9000, "desc": "+110 атк"},
    "missile_launcher": {"name": "Ракетница", "type": "weapon", "atk": 240, "price": 55000, "desc": "+240 атк"},
    "cryolator": {"name": "Криолятор", "type": "weapon", "atk": 160, "price": 28000, "desc": "+160 атк"},
    "institute_rifle": {"name": "Винтовка Института", "type": "weapon", "atk": 180, "price": 38000, "desc": "+180 атк"},
    "deliverer": {"name": "Избавитель", "type": "weapon", "atk": 75, "price": 3500, "desc": "+75 атк"},
    "two_shot": {"name": "Двустволка", "type": "weapon", "atk": 85, "price": 4800, "desc": "+85 атк"},
    "combat_rifle": {"name": "Боевая винтовка", "type": "weapon", "atk": 100, "price": 7000, "desc": "+100 атк"},
    "radium_rifle": {"name": "Радиевая винтовка", "type": "weapon", "atk": 155, "price": 22000, "desc": "+155 атк"},
    "handmade_rifle": {"name": "Самодельная винтовка", "type": "weapon", "atk": 60, "price": 2200, "desc": "+60 атк"},
    "pipe_rifle": {"name": "Трубная винтовка", "type": "weapon", "atk": 48, "price": 1300, "desc": "+48 атк"},
    "pipe_revolver": {"name": "Трубный револьвер", "type": "weapon", "atk": 40, "price": 850, "desc": "+40 атк"},
    "double_barrel": {"name": "Двуствольный дробовик", "type": "weapon", "atk": 70, "price": 3200, "desc": "+70 атк"},
    "lever_action": {"name": "Винтовка с рычагом", "type": "weapon", "atk": 80, "price": 4200, "desc": "+80 атк"},
    "assault_carbine": {"name": "Штурмовой карабин", "type": "weapon", "atk": 115, "price": 9500, "desc": "+115 атк"},
    "broadsider": {"name": "Броудсайдер", "type": "weapon", "atk": 200, "price": 42000, "desc": "+200 атк"},
    "junk_jet": {"name": "Хламотрон", "type": "weapon", "atk": 90, "price": 5500, "desc": "+90 атк"},
    "railway": {"name": "Рельсотрон", "type": "weapon", "atk": 150, "price": 19000, "desc": "+150 атк"},
    "gamma_gun": {"name": "Гамма-пушка", "type": "weapon", "atk": 140, "price": 17000, "desc": "+140 атк"},
    "salvaged_assaultron": {"name": "Голова ассальтрона", "type": "weapon", "atk": 210, "price": 48000, "desc": "+210 атк"},
    "final_judgment": {"name": "Последний суд", "type": "weapon", "atk": 260, "price": 65000, "desc": "+260 атк"},
    "spray_n_pray": {"name": "Стреляй-молись", "type": "weapon", "atk": 130, "price": 15000, "desc": "+130 атк"},
    "the_problem_solver": {"name": "Решала", "type": "weapon", "atk": 175, "price": 35000, "desc": "+175 атк"},
    "killing_time": {"name": "Время убивать", "type": "weapon", "atk": 185, "price": 40000, "desc": "+185 атк"},
    "overseers_guardian": {"name": "Страж Смотрителя", "type": "weapon", "atk": 165, "price": 30000, "desc": "+165 атк"},
    "wazer_wifle": {"name": "Вазер-вайфл", "type": "weapon", "atk": 205, "price": 47000, "desc": "+205 атк"},
    "nuka_nuke": {"name": "Ядер-граната", "type": "weapon", "atk": 350, "price": 150000, "desc": "+350 атк"},
    "quantum_blaster": {"name": "Квантовый бластер", "type": "weapon", "atk": 380, "price": 180000, "desc": "+380 атк"},
    "annihilator": {"name": "Аннигилятор", "type": "weapon", "atk": 450, "price": 280000, "desc": "+450 атк"},
    "world_ender": {"name": "Конец Света", "type": "weapon", "atk": 550, "price": 500000, "desc": "+550 атк"},


    "chinese_assault": {"name": "Китайский автомат", "type": "weapon", "atk": 58, "price": 1900, "desc": "+58 атк"},
    "hunting_shotgun": {"name": "Охотничий дробовик", "type": "weapon", "atk": 72, "price": 3400, "desc": "+72 атк"},
    "laser_musket": {"name": "Лазерный мушкет", "type": "weapon", "atk": 98, "price": 6800, "desc": "+98 атк"},
    "gauss_pistol": {"name": "Пистолет Гаусса", "type": "weapon", "atk": 85, "price": 5000, "desc": "+85 атк"},
    "plasma_shotgun": {"name": "Плазменный дробовик", "type": "weapon", "atk": 120, "price": 12000, "desc": "+120 атк"},
    "automatic_laser": {"name": "Авто-лазер", "type": "weapon", "atk": 148, "price": 18000, "desc": "+148 атк"},
    "incinerator": {"name": "Инсинератор", "type": "weapon", "atk": 190, "price": 36000, "desc": "+190 атк"},
    "arc_welder": {"name": "Дуговой сварщик", "type": "weapon", "atk": 115, "price": 10000, "desc": "+115 атк"},
    "shishkebab": {"name": "Шашлык", "type": "weapon", "atk": 65, "price": 2800, "desc": "+65 атк"},
    "ripper": {"name": "Потрошитель", "type": "weapon", "atk": 55, "price": 2000, "desc": "+55 атк"},
    "super_sledge": {"name": "Суперкувалда", "type": "weapon", "atk": 140, "price": 16000, "desc": "+140 атк"},
    "deathclaw_gauntlet": {"name": "Коготь когтя смерти", "type": "weapon", "atk": 160, "price": 25000, "desc": "+160 атк"},
    "power_fist": {"name": "Силовой кулак", "type": "weapon", "atk": 130, "price": 14000, "desc": "+130 атк"},
    "ballistic_fist": {"name": "Баллистический кулак", "type": "weapon", "atk": 175, "price": 32000, "desc": "+175 атк"},
    "zap_glove": {"name": "Электроперчатка", "type": "weapon", "atk": 100, "price": 7500, "desc": "+100 атк"},
    "disintegrator": {"name": "Дезинтегратор", "type": "weapon", "atk": 280, "price": 85000, "desc": "+280 атк"},
    "holo_rifle": {"name": "Голо-винтовка", "type": "weapon", "atk": 230, "price": 52000, "desc": "+230 атк"},
    "pulse_rifle": {"name": "Импульсная винтовка", "type": "weapon", "atk": 215, "price": 48000, "desc": "+215 атк"},
    "solar_cannon": {"name": "Солнечная пушка", "type": "weapon", "atk": 310, "price": 95000, "desc": "+310 атк"},
    "void_cannon": {"name": "Пушка Бездны", "type": "weapon", "atk": 480, "price": 350000, "desc": "+480 атк"},
    "star_destroyer": {"name": "Звездоруб", "type": "weapon", "atk": 600, "price": 600000, "desc": "+600 атк"},
    "god_slayer": {"name": "Богоубийца", "type": "weapon", "atk": 750, "price": 1000000, "desc": "+750 атк"},

    # ===== БРОНЯ =====
    "leather_armor": {"name": "Кожаная броня", "type": "armor", "def": 8, "price": 90, "desc": "+8 защ"},
    "reinforced_leather": {"name": "Усиленная кожа", "type": "armor", "def": 15, "price": 250, "desc": "+15 защ"},
    "metal_armor": {"name": "Металлическая броня", "type": "armor", "def": 24, "price": 500, "desc": "+24 защ"},
    "combat_armor": {"name": "Боевая броня", "type": "armor", "def": 38, "price": 1300, "desc": "+38 защ"},
    "riot_armor": {"name": "Штурмовая броня", "type": "armor", "def": 52, "price": 2800, "desc": "+52 защ"},
    "synth_armor": {"name": "Синт-броня", "type": "armor", "def": 65, "price": 4800, "desc": "+65 защ"},
    "power_armor": {"name": "Силовая броня", "type": "armor", "def": 80, "price": 8500, "desc": "+80 защ"},
    "t45": {"name": "T-45", "type": "armor", "def": 95, "price": 13000, "desc": "+95 защ"},
    "t51": {"name": "T-51b", "type": "armor", "def": 115, "price": 20000, "desc": "+115 защ"},
    "t60": {"name": "T-60", "type": "armor", "def": 135, "price": 30000, "desc": "+135 защ"},
    "x01": {"name": "X-01", "type": "armor", "def": 160, "price": 48000, "desc": "+160 защ"},
    "enclave": {"name": "Броня Анклава", "type": "armor", "def": 190, "price": 75000, "desc": "+190 защ"},
    "hellfire": {"name": "Адский огонь", "type": "armor", "def": 230, "price": 120000, "desc": "+230 защ"},
    "quantum": {"name": "Квантовая броня", "type": "armor", "def": 280, "price": 220000, "desc": "+280 защ"},
    "raider_armor": {"name": "Броня рейдеров", "type": "armor", "def": 28, "price": 700, "desc": "+28 защ"},
    "marine_armor": {"name": "Морская броня", "type": "armor", "def": 100, "price": 16000, "desc": "+100 защ"},
    "robot_armor": {"name": "Робо-броня", "type": "armor", "def": 70, "price": 6000, "desc": "+70 защ"},
    "vault_suit": {"name": "Комбинезон Убежища", "type": "armor", "def": 12, "price": 180, "desc": "+12 защ"},
    "atom_cat": {"name": "Броня Atom Cats", "type": "armor", "def": 145, "price": 38000, "desc": "+145 защ"},
    "tesla_armor": {"name": "Тесла-броня", "type": "armor", "def": 175, "price": 60000, "desc": "+175 защ"},
    "overboss": {"name": "Броня Овербосса", "type": "armor", "def": 210, "price": 95000, "desc": "+210 защ"},
    "legendary": {"name": "Легендарная броня", "type": "armor", "def": 320, "price": 350000, "desc": "+320 защ"},

    # ===== РАСХОДНИКИ =====
    "stimpack": {"name": "Стимпак", "type": "consumable", "heal": 80, "price": 50, "desc": "+80 HP"},
    "super_stim": {"name": "Суперстим", "type": "consumable", "heal": 220, "price": 160, "desc": "+220 HP"},
    "ultra_stim": {"name": "Ультрастим", "type": "consumable", "heal": 450, "price": 380, "desc": "+450 HP"},
    "energy_drink": {"name": "Энергетик", "type": "consumable", "energy": 35, "price": 90, "desc": "+35 энергии"},
    "super_energy": {"name": "Суперэнергетик", "type": "consumable", "energy": 70, "price": 200, "desc": "+70 энергии"},
    "mega_energy": {"name": "Мега-энергетик", "type": "consumable", "energy": 120, "price": 400, "desc": "+120 энергии"},
    "medkit": {"name": "Аптечка", "type": "consumable", "heal": 150, "energy": 20, "price": 200, "desc": "+150 HP +20 энергии"},
    "radaway": {"name": "Антирадин", "type": "consumable", "heal": 60, "price": 80, "desc": "+60 HP"},
    "buffout": {"name": "Баффаут", "type": "consumable", "heal": 100, "price": 250, "desc": "+100 HP"},
    "psycho": {"name": "Психо", "type": "consumable", "heal": 50, "price": 300, "desc": "+50 HP"},
    "mentats": {"name": "Метаты", "type": "consumable", "heal": 40, "price": 150, "desc": "+40 HP"},
    "jet": {"name": "Винт", "type": "consumable", "energy": 50, "price": 180, "desc": "+50 энергии"},
    "quantum": {"name": "Ядер-Кола Квантум", "type": "consumable", "heal": 200, "energy": 40, "price": 350, "desc": "+200 HP +40 энергии"},
}

HOUSES = {
    0: {"name": "Нет дома", "price": 0, "hp_bonus": 0, "energy_bonus": 0, "income": 0},
    1: {"name": "Палатка", "price": 1000, "hp_bonus": 20, "energy_bonus": 10, "income": 15},
    2: {"name": "Лачуга", "price": 3000, "hp_bonus": 45, "energy_bonus": 20, "income": 35},
    3: {"name": "Домик", "price": 8000, "hp_bonus": 80, "energy_bonus": 35, "income": 80},
    4: {"name": "Коттедж", "price": 18000, "hp_bonus": 130, "energy_bonus": 55, "income": 160},
    5: {"name": "Особняк", "price": 40000, "hp_bonus": 200, "energy_bonus": 85, "income": 320},
    6: {"name": "Вилла", "price": 90000, "hp_bonus": 300, "energy_bonus": 130, "income": 650},
    7: {"name": "Бункер-резиденция", "price": 200000, "hp_bonus": 450, "energy_bonus": 190, "income": 1300},
    8: {"name": "Цитадель", "price": 450000, "hp_bonus": 700, "energy_bonus": 280, "income": 2800},
    9: {"name": "Подземный комплекс", "price": 1000000, "hp_bonus": 1000, "energy_bonus": 400, "income": 5500},
    10: {"name": "Империя Убежища", "price": 2500000, "hp_bonus": 1500, "energy_bonus": 600, "income": 12000},
    11: {"name": "Небесный дворец", "price": 5000000, "hp_bonus": 2000, "energy_bonus": 800, "income": 22000},
    12: {"name": "Космическая станция", "price": 12000000, "hp_bonus": 3000, "energy_bonus": 1200, "income": 50000},
}

VEHICLES = {
    "none": {"name": "Пешком", "price": 0, "atk_bonus": 0},
    "bike": {"name": "Мотоцикл", "price": 2800, "atk_bonus": 8},
    "scooter": {"name": "Скутер", "price": 1800, "atk_bonus": 5},
    "buggy": {"name": "Багги", "price": 8500, "atk_bonus": 18},
    "pickup": {"name": "Пикап", "price": 14000, "atk_bonus": 25},
    "truck": {"name": "Грузовик", "price": 25000, "atk_bonus": 35},
    "hummer": {"name": "Хаммер", "price": 48000, "atk_bonus": 50},
    "apc": {"name": "БТР", "price": 85000, "atk_bonus": 70},
    "tank": {"name": "Танк", "price": 160000, "atk_bonus": 100},
    "heli": {"name": "Вертолёт", "price": 320000, "atk_bonus": 150},
    "mech": {"name": "Боевой мех", "price": 700000, "atk_bonus": 230},
    "fortress": {"name": "Мобильная крепость", "price": 1500000, "atk_bonus": 350},
    "jet": {"name": "Истребитель", "price": 3000000, "atk_bonus": 500},
    "spaceship": {"name": "Корабль", "price": 8000000, "atk_bonus": 800},
}

BUSINESSES = {
    "water": {"name": "Добыча воды", "price": 2000, "income": 28},
    "scrap": {"name": "Металлолом", "price": 5000, "income": 65},
    "farm": {"name": "Грибная ферма", "price": 9000, "income": 100},
    "bar": {"name": "Бар «Радиация»", "price": 16000, "income": 170},
    "workshop": {"name": "Мастерская", "price": 30000, "income": 300},
    "clinic": {"name": "Подпольная клиника", "price": 45000, "income": 420},
    "casino": {"name": "Казино", "price": 70000, "income": 650},
    "factory": {"name": "Завод стимуляторов", "price": 130000, "income": 1100},
    "arena": {"name": "Арена боёв", "price": 220000, "income": 1800},
    "lab": {"name": "Секретная лаборатория", "price": 400000, "income": 3000},
    "oil": {"name": "Нефтяная вышка", "price": 750000, "income": 5200},
    "empire": {"name": "Торговая империя", "price": 1500000, "income": 10000},
    "bank": {"name": "Банк Убежища", "price": 3000000, "income": 20000},
    "spaceport": {"name": "Космопорт", "price": 7000000, "income": 45000},
}

CHILD_NAMES = ["Алекс", "Макс", "Саша", "Ника", "Лёня", "Кира", "Рома", "Вика", "Даня", "Мира", "Артём", "Соня", "Егор", "Алина", "Тимур", "Лина", "Марк", "Ева", "Лев", "Аня"]

# ====================== БАЗА ДАННЫХ + МИГРАЦИЯ ======================

async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        # Основная таблица
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                name TEXT,
                level INTEGER DEFAULT 1,
                exp INTEGER DEFAULT 0,
                gold INTEGER DEFAULT 350,
                crystals INTEGER DEFAULT 8,
                hp INTEGER DEFAULT 130,
                max_hp INTEGER DEFAULT 130,
                energy INTEGER DEFAULT 80,
                max_energy INTEGER DEFAULT 80,
                attack INTEGER DEFAULT 16,
                defense INTEGER DEFAULT 7,
                location TEXT DEFAULT 'wasteland',
                weapon TEXT,
                armor TEXT,
                house_level INTEGER DEFAULT 0,
                vehicle TEXT DEFAULT 'none',
                partner_id INTEGER,
                child_name TEXT,
                child_age INTEGER DEFAULT 0,
                child_hunger INTEGER DEFAULT 100,
                child_exp INTEGER DEFAULT 0,
                child_grown INTEGER DEFAULT 0,
                last_sex TEXT,
                last_daily TEXT,
                last_energy TEXT,
                last_business TEXT,
                referrer_id INTEGER,
                kills INTEGER DEFAULT 0,
                bosses_killed INTEGER DEFAULT 0,
                pvp_wins INTEGER DEFAULT 0,
                created_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                user_id INTEGER,
                item_id TEXT,
                quantity INTEGER DEFAULT 1,
                PRIMARY KEY (user_id, item_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_businesses (
                user_id INTEGER,
                business_id TEXT,
                PRIMARY KEY (user_id, business_id)
            )
        """)
        await db.commit()
        await init_economy(db)
        await init_matches(db)
        await clans.init_clans(db)

        # Миграция — добавляем недостающие колонки (если база старая)
        columns_to_add = [
            ("partner_id", "INTEGER"),
            ("child_name", "TEXT"),
            ("child_age", "INTEGER DEFAULT 0"),
            ("child_hunger", "INTEGER DEFAULT 100"),
            ("child_exp", "INTEGER DEFAULT 0"),
            ("child_grown", "INTEGER DEFAULT 0"),
            ("last_sex", "TEXT"),
            ("vehicle", "TEXT DEFAULT 'none'"),
            ("house_level", "INTEGER DEFAULT 0"),
            ("pvp_wins", "INTEGER DEFAULT 0"),
            ("bosses_killed", "INTEGER DEFAULT 0"),
            ("kills", "INTEGER DEFAULT 0"),
            ("last_business", "TEXT"),
            ("last_energy", "TEXT"),
            ("last_daily", "TEXT"),
            ("crystals", "INTEGER DEFAULT 8"),
            ("max_energy", "INTEGER DEFAULT 80"),
            ("energy", "INTEGER DEFAULT 80"),
            ("bank", "INTEGER DEFAULT 0"),
            ("bank_base", "INTEGER DEFAULT 0"),
            ("bank_at", "INTEGER"),
        ]

        for col_name, col_type in columns_to_add:
            try:
                await db.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}")
                await db.commit()
                logger.info(f"Добавлена колонка: {col_name}")
            except Exception:
                pass  # колонка уже существует
        await init_interest(db)

async def get_user(user_id: int) -> Optional[dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

async def create_user(user_id: int, username: str, name: str, referrer_id=None):
    async with aiosqlite.connect(DB_NAME) as db:
        now = datetime.now().isoformat()
        await db.execute("""
            INSERT INTO users (user_id, username, name, referrer_id, created_at, last_energy, last_business, vehicle, house_level)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'none', 0)
        """, (user_id, username, name, referrer_id, now, now, now))
        await db.execute("INSERT OR IGNORE INTO inventory (user_id, item_id, quantity) VALUES (?, 'stimpack', 5)", (user_id,))
        await db.execute("INSERT OR IGNORE INTO inventory (user_id, item_id, quantity) VALUES (?, 'energy_drink', 2)", (user_id,))
        await db.commit()

async def update_user(user_id: int, **kwargs):
    if not kwargs:
        return
    sets = ", ".join(f"{k}=?" for k in kwargs)
    values = list(kwargs.values()) + [user_id]
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(f"UPDATE users SET {sets} WHERE user_id=?", values)
        await db.commit()

async def add_item(user_id: int, item_id: str, qty: int = 1):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            INSERT INTO inventory (user_id, item_id, quantity) VALUES (?, ?, ?)
            ON CONFLICT(user_id, item_id) DO UPDATE SET quantity = quantity + excluded.quantity
        """, (user_id, item_id, qty))
        await db.commit()

async def get_inventory(user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT item_id, quantity FROM inventory WHERE user_id=? AND quantity > 0", (user_id,)) as cur:
            return [dict(r) for r in await cur.fetchall()]

async def remove_item(user_id: int, item_id: str, qty: int = 1) -> bool:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT quantity FROM inventory WHERE user_id=? AND item_id=?", (user_id, item_id)) as cur:
            row = await cur.fetchone()
        if not row or row[0] < qty:
            return False
        if row[0] == qty:
            await db.execute("DELETE FROM inventory WHERE user_id=? AND item_id=?", (user_id, item_id))
        else:
            await db.execute("UPDATE inventory SET quantity = quantity - ? WHERE user_id=? AND item_id=?", (qty, user_id, item_id))
        await db.commit()
        return True

def calc_exp(level: int) -> int:
    return int(100 * (level ** 1.38))

async def add_exp(user_id: int, amount: int):
    u = await get_user(user_id)
    if not u:
        return 0, False
    new_exp = u["exp"] + amount
    level = u["level"]
    leveled = False
    while new_exp >= calc_exp(level):
        new_exp -= calc_exp(level)
        level += 1
        leveled = True
        house = HOUSES.get(u.get("house_level") or 0, HOUSES[0])
        child_bonus_hp = 50 if u.get("child_grown") else 0
        child_bonus_atk = 20 if u.get("child_grown") else 0
        await update_user(user_id,
            level=level,
            max_hp=130 + (level-1)*22 + house["hp_bonus"] + child_bonus_hp,
            max_energy=80 + (level-1)*4 + house["energy_bonus"],
            attack=16 + (level-1)*5 + child_bonus_atk,
            defense=7 + (level-1)*3,
            hp=130 + (level-1)*22 + house["hp_bonus"] + child_bonus_hp,
            energy=80 + (level-1)*4 + house["energy_bonus"]
        )
        u = await get_user(user_id)
    await update_user(user_id, exp=new_exp, level=level)
    return level, leveled

async def regenerate_energy(user_id: int):
    u = await get_user(user_id)
    if not u:
        return
    last_str = u.get("last_energy")
    if not last_str:
        await update_user(user_id, last_energy=datetime.now().isoformat())
        return
    try:
        last = datetime.fromisoformat(last_str)
    except:
        await update_user(user_id, last_energy=datetime.now().isoformat())
        return
    minutes = int((datetime.now() - last).total_seconds() // 60)
    if minutes >= 3:
        gain = minutes // 3
        new_e = min(u.get("max_energy", 80), u.get("energy", 80) + gain)
        await update_user(user_id, energy=new_e, last_energy=datetime.now().isoformat())

def get_player_attack(u: dict) -> int:
    base = 16 + (u.get("level", 1)-1)*5
    if u.get("child_grown"):
        base += 20
    weapon_atk = 0
    if u.get("weapon") and u["weapon"] in SHOP:
        weapon_atk = SHOP[u["weapon"]].get("atk", 0)
    vehicle_atk = VEHICLES.get(u.get("vehicle") or "none", {}).get("atk_bonus", 0)
    return base + weapon_atk + vehicle_atk

def get_player_defense(u: dict) -> int:
    base = 7 + (u.get("level", 1)-1)*3
    armor_def = 0
    if u.get("armor") and u["armor"] in SHOP:
        armor_def = SHOP[u["armor"]].get("def", 0)
    return base + armor_def

pvp.game.update(get_user=get_user, attack=get_player_attack, defense=get_player_defense)
clans.game.update(get_user=get_user, attack=get_player_attack, defense=get_player_defense, admins=ADMIN_IDS)
ADMIN_BUTTON = "🔧 Админ"

# ====================== КЛАВИАТУРЫ ======================

def main_kb(user_id: int = 0):
    keyboard = [
        [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="⚔️ Бой")],
        [KeyboardButton(text="👑 Боссы"), KeyboardButton(text="🗡️ PvP")],
        [KeyboardButton(text="🏠 Дом"), KeyboardButton(text="🚗 Гараж")],
        [KeyboardButton(text="💼 Бизнес"), KeyboardButton(text="🛒 Магазин")],
        [KeyboardButton(text=BANK_BUTTON), KeyboardButton(text=CASINO_BUTTON)],
        [KeyboardButton(text="💍 Семья"), KeyboardButton(text="🎒 Инвентарь")],
        [KeyboardButton(text="🗺️ Локации"), KeyboardButton(text="🎁 Ежедневка")],
        [KeyboardButton(text="🏆 Топ"), KeyboardButton(text="ℹ️ Помощь")],
        [KeyboardButton(text=clans.CLAN_BUTTON)],
    ]
    if user_id in ADMIN_IDS:
        keyboard.append([KeyboardButton(text=ADMIN_BUTTON)])
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)

def battle_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Атака", callback_data="b_atk")],
        [
            InlineKeyboardButton(text="💊 Стимпак", callback_data="b_heal"),
            InlineKeyboardButton(text="⚡ Энергия", callback_data="b_en")
        ],
        [InlineKeyboardButton(text="🏃 Сбежать", callback_data="b_run")]
    ])

# ====================== ХЕНДЛЕРЫ ======================

MENU_BUTTONS = {button.text for row in main_kb(ADMIN_IDS[0]).keyboard for button in row}

@dp.message.outer_middleware()
async def menu_cancels_input(handler, message: Message, data: dict):
    """Кнопка меню отменяет ожидание ввода (ID, суммы, ставки), но не бой."""
    if message.text in MENU_BUTTONS:
        raw_state = data.get("raw_state") or ""
        if raw_state.startswith(("Form:", "Money:", "Game:")):
            await data["state"].set_state(None)
            data["raw_state"] = None
    return await handler(message, data)

@dp.message(CommandStart())
async def cmd_start(message: Message):
    try:
        uid = message.from_user.id
        user = await get_user(uid)
        args = message.text.split()
        ref = None
        if len(args) > 1 and args[1].isdigit():
            ref = int(args[1])
            if ref == uid:
                ref = None

        if not user:
            await create_user(uid, message.from_user.username or "", message.from_user.full_name or "Рейдер", ref)
            if ref:
                r = await get_user(ref)
                if r:
                    await update_user(ref, crystals=(r.get("crystals") or 0) + 15, gold=(r.get("gold") or 0) + 250)
                    try:
                        await bot.send_message(ref, "🎉 Новый реферал! +15💎 +250💰")
                    except:
                        pass
            await message.answer(
                "☢️ <b>Добро пожаловать в Рейдеры Убежища!</b>\n\n"
                "Большой игровой бот:\n"
                "• 8 локаций + много боссов\n"
                "• Дом, машины, бизнес\n"
                "• PvP и Семья\n"
                "• Огромный магазин\n\n"
                "Нажми кнопки ниже!",
                reply_markup=main_kb(uid),
                parse_mode="HTML"
            )
        else:
            await regenerate_energy(uid)
            await message.answer("С возвращением!", reply_markup=main_kb(uid))
    except Exception as e:
        logger.exception("Ошибка в /start")
        await message.answer("Произошла ошибка. Попробуй ещё раз /start")

@dp.message(F.text == "👤 Профиль")
async def profile(message: Message):
    try:
        await regenerate_energy(message.from_user.id)
        u = await get_user(message.from_user.id)
        if not u:
            return await message.answer("Сначала нажми /start")

        w = "Нет"
        if u.get("weapon") and u["weapon"] in SHOP:
            w = SHOP[u["weapon"]]["name"]
        a = "Нет"
        if u.get("armor") and u["armor"] in SHOP:
            a = SHOP[u["armor"]]["name"]

        h = HOUSES.get(u.get("house_level") or 0, HOUSES[0])["name"]
        v = VEHICLES.get(u.get("vehicle") or "none", VEHICLES["none"])["name"]

        partner = "Нет"
        if u.get("partner_id"):
            p = await get_user(u["partner_id"])
            partner = p["name"] if p else "Неизвестно"

        child = u.get("child_name") or "Нет"
        grown = " (вырос!)" if u.get("child_grown") else ""

        atk = get_player_attack(u)
        defense = get_player_defense(u)

        text = (
            f"👤 <b>{u.get('name', 'Рейдер')}</b>\n"
            f"Уровень: <b>{u.get('level', 1)}</b> ({u.get('exp', 0)}/{calc_exp(u.get('level', 1))} XP)\n"
            f"❤️ {u.get('hp', 0)}/{u.get('max_hp', 130)}   ⚡ {u.get('energy', 0)}/{u.get('max_energy', 80)}\n"
            f"⚔️ Атака: {atk}   🛡️ Защита: {defense}\n"
            f"💰 {u.get('gold', 0)}   🏦 {u.get('bank') or 0}   💎 {u.get('crystals', 0)}\n"
            f"🆔 <code>{u['user_id']}</code>\n\n"
            f"🔫 {w}\n🦺 {a}\n🏠 {h}\n🚗 {v}\n"
            f"💍 Пара: {partner}\n👶 Ребёнок: {child}{grown}\n\n"
            f"☠️ {u.get('kills', 0)} | 👑 {u.get('bosses_killed', 0)} | PvP: {u.get('pvp_wins', 0)}"
        )
        await message.answer(text, parse_mode="HTML")
    except Exception as e:
        logger.exception("Ошибка профиля")
        await message.answer("Ошибка профиля. Напиши /start")

@dp.message(F.text == "⚔️ Бой")
async def start_fight(message: Message, state: FSMContext):
    try:
        uid = message.from_user.id
        now = time.time()
        if uid in last_action and now - last_action[uid] < 1.5:
            return await message.answer("Подожди немного...")
        last_action[uid] = now

        await regenerate_energy(uid)
        u = await get_user(uid)
        if not u:
            return await message.answer("Сначала /start")
        if (u.get("hp") or 0) <= 0:
            return await message.answer("Ты мёртв. Используй стимпак из инвентаря.")

        loc_id = u.get("location") or "wasteland"
        loc = LOCATIONS.get(loc_id, LOCATIONS["wasteland"])
        energy = u.get("energy") or 0
        if energy < loc["energy_cost"]:
            return await message.answer(f"Мало энергии! Нужно {loc['energy_cost']}⚡")

        mname = random.choice(loc["monsters"])
        base = MONSTERS[mname]
        monster = {
            "name": mname,
            "hp": base["hp"],
            "max_hp": base["hp"],
            "atk": base["atk"],
            "def": base["def"],
            "exp": base["exp"],
            "gold": base["gold"],
            "is_boss": False
        }

        await update_user(uid, energy=energy - loc["energy_cost"])
        await state.set_state(BattleState.fighting)
        await state.update_data(monster=monster)

        await message.answer(
            f"⚔️ <b>Бой!</b>\n\n"
            f"<b>{mname.title()}</b>\n"
            f"❤️ {monster['hp']}/{monster['max_hp']}\n"
            f"⚔️ {monster['atk']} | 🛡️ {monster['def']}\n\n"
            f"Твоё HP: {u.get('hp')}/{u.get('max_hp')}",
            reply_markup=battle_kb(),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.exception("Ошибка боя")
        await message.answer("Ошибка запуска боя")

@dp.message(F.text == "👑 Боссы")
async def bosses_menu(message: Message):
    u = await get_user(message.from_user.id)
    if not u:
        return await message.answer("Сначала /start")
    loc = u.get("location") or "wasteland"
    if loc not in BOSSES:
        return await message.answer("В этой локации нет боссов.")
    b = InlineKeyboardBuilder()
    for i, boss in enumerate(BOSSES[loc]):
        b.button(text=f"{boss['name']} ({boss['energy']}⚡)", callback_data=f"boss_{i}")
    b.adjust(1)
    await message.answer(
        f"👑 Боссы — <b>{LOCATIONS[loc]['name']}</b>",
        reply_markup=b.as_markup(),
        parse_mode="HTML"
    )

@dp.callback_query(F.data.startswith("boss_"))
async def fight_boss(callback: CallbackQuery, state: FSMContext):
    try:
        idx = int(callback.data.split("_")[1])
        u = await get_user(callback.from_user.id)
        loc = u.get("location") or "wasteland"
        if loc not in BOSSES or idx >= len(BOSSES[loc]):
            return await callback.answer("Ошибка", show_alert=True)
        boss = BOSSES[loc][idx]
        if (u.get("energy") or 0) < boss["energy"]:
            return await callback.answer("Мало энергии!", show_alert=True)
        if (u.get("hp") or 0) <= 0:
            return await callback.answer("Ты мёртв!", show_alert=True)

        monster = {
            "name": boss["name"],
            "hp": boss["hp"],
            "max_hp": boss["hp"],
            "atk": boss["atk"],
            "def": boss["def"],
            "exp": boss["exp"],
            "gold": boss["gold"],
            "is_boss": True
        }
        await update_user(callback.from_user.id, energy=u["energy"] - boss["energy"])
        await state.set_state(BattleState.fighting)
        await state.update_data(monster=monster)
        await callback.message.edit_text(
            f"👑 <b>БОСС!</b>\n\n"
            f"<b>{boss['name']}</b>\n"
            f"❤️ {boss['hp']}\n⚔️ {boss['atk']} | 🛡️ {boss['def']}\n\n"
            f"Твоё HP: {u.get('hp')}/{u.get('max_hp')}",
            reply_markup=battle_kb(),
            parse_mode="HTML"
        )
        await callback.answer()
    except Exception as e:
        logger.exception("Ошибка босса")
        await callback.answer("Ошибка", show_alert=True)

@dp.callback_query(BattleState.fighting, F.data == "b_atk")
async def atk(callback: CallbackQuery, state: FSMContext):
    try:
        data = await state.get_data()
        m = data.get("monster")
        if not m:
            await state.clear()
            return await callback.answer("Бой закончен")
        u = await get_user(callback.from_user.id)
        if not u:
            return

        player_atk = get_player_attack(u)
        dmg = max(1, player_atk - m["def"] // 2 + random.randint(-7, 12))
        m["hp"] -= dmg
        text = f"Ты нанёс <b>{dmg}</b> урона!\n"

        if m["hp"] <= 0:
            gold = random.randint(*m["gold"])
            await update_user(callback.from_user.id,
                              gold=(u.get("gold") or 0) + gold,
                              kills=(u.get("kills") or 0) + 1)
            if m.get("is_boss"):
                await update_user(callback.from_user.id, bosses_killed=(u.get("bosses_killed") or 0) + 1)
            lvl, up = await add_exp(callback.from_user.id, m["exp"])
            text += f"\n🎉 <b>Победа!</b>\n+{gold}💰 +{m['exp']} XP"
            if up:
                text += f"\n🆙 Новый уровень: {lvl}!"
            await state.clear()
            await callback.message.edit_text(text, parse_mode="HTML")
            await callback.answer()
            return

        player_def = get_player_defense(u)
        dmg2 = max(1, m["atk"] - player_def // 2 + random.randint(-5, 9))
        nhp = max(0, (u.get("hp") or 0) - dmg2)
        await update_user(callback.from_user.id, hp=nhp)
        text += f"Враг нанёс <b>{dmg2}</b> урона!\n\n"
        text += f"❤️ {m['name'].title()}: {max(0, m['hp'])}/{m['max_hp']}\n❤️ Ты: {nhp}/{u.get('max_hp')}"

        if nhp <= 0:
            text += "\n\n💀 <b>Ты погиб...</b>"
            await state.clear()
            await callback.message.edit_text(text, parse_mode="HTML")
        else:
            await state.update_data(monster=m)
            await callback.message.edit_text(text, reply_markup=battle_kb(), parse_mode="HTML")
        await callback.answer()
    except Exception as e:
        logger.exception("Ошибка атаки")
        await callback.answer("Ошибка боя")

@dp.callback_query(BattleState.fighting, F.data == "b_heal")
async def bheal(callback: CallbackQuery, state: FSMContext):
    if not await remove_item(callback.from_user.id, "stimpack"):
        return await callback.answer("Нет стимпаков!", show_alert=True)
    u = await get_user(callback.from_user.id)
    new_hp = min(u.get("max_hp", 130), (u.get("hp") or 0) + 80)
    await update_user(callback.from_user.id, hp=new_hp)
    await callback.answer("+80 HP")

@dp.callback_query(BattleState.fighting, F.data == "b_en")
async def ben(callback: CallbackQuery, state: FSMContext):
    if not await remove_item(callback.from_user.id, "energy_drink"):
        return await callback.answer("Нет энергетиков!", show_alert=True)
    u = await get_user(callback.from_user.id)
    new_e = min(u.get("max_energy", 80), (u.get("energy") or 0) + 35)
    await update_user(callback.from_user.id, energy=new_e)
    await callback.answer("+35 энергии")

@dp.callback_query(BattleState.fighting, F.data == "b_run")
async def brun(callback: CallbackQuery, state: FSMContext):
    if random.random() < 0.55:
        await state.clear()
        await callback.message.edit_text("🏃 Удалось сбежать!")
    else:
        u = await get_user(callback.from_user.id)
        data = await state.get_data()
        m = data.get("monster", {})
        dmg = max(1, m.get("atk", 20) // 2)
        nhp = max(0, (u.get("hp") or 0) - dmg)
        await update_user(callback.from_user.id, hp=nhp)
        if nhp <= 0:
            await state.clear()
            await callback.message.edit_text("💀 Погиб при побеге...")
        else:
            await callback.message.edit_text(
                f"Не удалось! -{dmg} HP\n❤️ {nhp}/{u.get('max_hp')}",
                reply_markup=battle_kb()
            )
    await callback.answer()

# ====================== СЕМЬЯ ======================

@dp.message(F.text == "💍 Семья")
async def family_menu(message: Message):
    u = await get_user(message.from_user.id)
    if not u:
        return await message.answer("Сначала /start")

    text = "💍 <b>Семья</b>\n\n"
    builder = InlineKeyboardBuilder()

    if u.get("partner_id"):
        partner = await get_user(u["partner_id"])
        pname = partner["name"] if partner else "Неизвестно"
        text += f"Супруг(а): <b>{pname}</b>\n"

        if u.get("child_name"):
            grown = " (вырос!)" if u.get("child_grown") else ""
            text += (
                f"\n👶 Ребёнок: <b>{u['child_name']}</b>{grown}\n"
                f"Возраст: {u.get('child_age', 0)} дней\n"
                f"Сытость: {u.get('child_hunger', 100)}/100\n"
                f"Опыт: {u.get('child_exp', 0)}/100\n"
            )
            if not u.get("child_grown"):
                builder.button(text="🍽 Покормить (50💰)", callback_data="feed_child")
                builder.button(text="📚 Развить ребёнка", callback_data="train_child")
        else:
            text += "\nДетей пока нет.\n"
            builder.button(text="🔞 Попытаться завести ребёнка", callback_data="try_child")
        builder.button(text="💔 Развестись", callback_data="divorce_ask")
    else:
        text += "Ты пока не в браке.\nНажми кнопку и введи ID игрока."
        builder.button(text="💍 Сделать предложение", callback_data="start_marry")

    builder.adjust(1)
    await message.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "start_marry")
async def start_marry(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.answer("Введи ID игрока, которому хочешь сделать предложение:")
    await state.set_state(Form.marry_id)
    await callback.answer()

@dp.message(Form.marry_id)
async def process_marry(message: Message, state: FSMContext):
    try:
        target_id = int(message.text.strip())
    except:
        await message.answer("Нужен числовой ID")
        return

    me = await get_user(message.from_user.id)
    target = await get_user(target_id)

    if not target:
        await message.answer("Игрок не найден")
        await state.clear()
        return
    if me.get("partner_id") or target.get("partner_id"):
        await message.answer("Кто-то из вас уже в отношениях")
        await state.clear()
        return
    if target_id == message.from_user.id:
        await message.answer("Нельзя жениться на себе")
        await state.clear()
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_marry_{message.from_user.id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data="decline_marry")]
    ])
    try:
        await bot.send_message(
            target_id,
            f"💍 <b>{me.get('name')}</b> делает тебе предложение руки и сердца!",
            reply_markup=kb,
            parse_mode="HTML"
        )
        await message.answer("Предложение отправлено!")
    except:
        await message.answer("Не удалось отправить (игрок заблокировал бота?)")
    await state.clear()

@dp.callback_query(F.data.startswith("accept_marry_"))
async def accept_marry(callback: CallbackQuery):
    from_id = int(callback.data.split("_")[2])
    me_id = callback.from_user.id

    me = await get_user(me_id)
    other = await get_user(from_id)
    if not me or not other:
        return await callback.answer("Ошибка")
    if me.get("partner_id") or other.get("partner_id"):
        return await callback.answer("Уже кто-то в отношениях", show_alert=True)

    await update_user(from_id, partner_id=me_id)
    await update_user(me_id, partner_id=from_id)

    await callback.message.edit_text("💍 Поздравляем! Вы поженились!")
    try:
        await bot.send_message(from_id, "💍 Твоё предложение приняли! Теперь вы семья.")
    except:
        pass
    await callback.answer()

@dp.callback_query(F.data == "decline_marry")
async def decline_marry(callback: CallbackQuery):
    await callback.message.edit_text("Предложение отклонено.")
    await callback.answer()

@dp.callback_query(F.data == "divorce_ask")
async def divorce_ask(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    if not u or not u.get("partner_id"):
        return await callback.answer("Ты не в браке", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💔 Да, развестись", callback_data=f"divorce_yes_{u['partner_id']}")],
        [InlineKeyboardButton(text="Отмена", callback_data="divorce_no")]
    ])
    warning = ""
    if u.get("child_name") and not u.get("child_grown"):
        warning = f"\n\nРебёнок {u['child_name']} ещё не вырос и пропадёт у обоих."
    await callback.message.edit_text(f"Точно развестись?{warning}", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("divorce_yes_"))
async def divorce_yes(callback: CallbackQuery):
    me_id = callback.from_user.id
    partner_id = int(callback.data.split("_")[2])
    u = await get_user(me_id)
    if not u or u.get("partner_id") != partner_id:
        return await callback.answer("Этот брак уже расторгнут", show_alert=True)
    async with aiosqlite.connect(DB_NAME) as db:
        for uid, other in ((me_id, partner_id), (partner_id, me_id)):
            # Невыросший ребёнок пропадает, выросший остаётся вместе с бонусом
            await db.execute("""
                UPDATE users SET child_name=NULL, child_age=0, child_hunger=100, child_exp=0
                WHERE user_id=? AND partner_id=? AND COALESCE(child_grown, 0)=0
            """, (uid, other))
            await db.execute("UPDATE users SET partner_id=NULL WHERE user_id=? AND partner_id=?", (uid, other))
        await db.commit()
    await callback.message.edit_text("💔 Вы развелись.")
    try:
        await bot.send_message(partner_id, f"💔 {u.get('name')} разводится с тобой. Брак расторгнут.")
    except:
        pass
    await callback.answer()

@dp.callback_query(F.data == "divorce_no")
async def divorce_no(callback: CallbackQuery):
    await callback.message.edit_text("Развод отменён.")
    await callback.answer()

@dp.callback_query(F.data == "try_child")
async def try_child(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    if not u.get("partner_id"):
        return await callback.answer("Сначала поженитесь", show_alert=True)
    if u.get("child_name"):
        return await callback.answer("У вас уже есть ребёнок", show_alert=True)
    partner = await get_user(u["partner_id"])
    if partner and partner.get("child_name"):
        return await callback.answer("У супруга уже есть ребёнок", show_alert=True)

    if u.get("last_sex"):
        try:
            last = datetime.fromisoformat(u["last_sex"])
            if datetime.now() - last < timedelta(hours=5):
                return await callback.answer("Кулдаун 5 часов", show_alert=True)
        except:
            pass

    now = datetime.now().isoformat()
    await update_user(callback.from_user.id, last_sex=now)
    await update_user(u["partner_id"], last_sex=now)

    if random.random() < 0.45:
        child_name = random.choice(CHILD_NAMES)
        await update_user(callback.from_user.id, child_name=child_name, child_age=0, child_hunger=100, child_exp=0, child_grown=0)
        await update_user(u["partner_id"], child_name=child_name, child_age=0, child_hunger=100, child_exp=0, child_grown=0)

        await callback.message.edit_text(
            f"👶 <b>Получилось!</b>\n\nУ вас родился ребёнок: <b>{child_name}</b>",
            parse_mode="HTML"
        )
        try:
            await bot.send_message(u["partner_id"], f"👶 У вас родился ребёнок: <b>{child_name}</b>!", parse_mode="HTML")
        except:
            pass
    else:
        await callback.answer("Не вышло... Попробуйте позже", show_alert=True)

@dp.callback_query(F.data == "feed_child")
async def feed_child(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    if not u.get("child_name") or u.get("child_grown"):
        return await callback.answer("Нечего кормить")
    if (u.get("gold") or 0) < 50:
        return await callback.answer("Нужно 50 золота", show_alert=True)

    new_hunger = min(100, (u.get("child_hunger") or 100) + 40)
    await update_user(callback.from_user.id, gold=u["gold"] - 50, child_hunger=new_hunger)
    if u.get("partner_id"):
        await update_user(u["partner_id"], child_hunger=new_hunger)
    await callback.answer(f"Покормлен! Сытость: {new_hunger}")

@dp.callback_query(F.data == "train_child")
async def train_child(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    if not u.get("child_name") or u.get("child_grown"):
        return await callback.answer("Нечего развивать")
    if (u.get("child_hunger") or 0) < 25:
        return await callback.answer("Ребёнок голоден", show_alert=True)

    exp_gain = random.randint(12, 22)
    new_exp = (u.get("child_exp") or 0) + exp_gain
    new_age = u.get("child_age") or 0
    new_hunger = max(0, (u.get("child_hunger") or 100) - 15)

    if new_exp >= 100:
        new_exp -= 100
        new_age += 1

    if new_age >= 12:
        await update_user(callback.from_user.id,
            child_exp=new_exp, child_age=new_age, child_hunger=new_hunger, child_grown=1,
            attack=(u.get("attack") or 16) + 20,
            max_hp=(u.get("max_hp") or 130) + 50,
            hp=(u.get("hp") or 0) + 50
        )
        if u.get("partner_id"):
            p = await get_user(u["partner_id"])
            if p:
                await update_user(u["partner_id"],
                    child_exp=new_exp, child_age=new_age, child_hunger=new_hunger, child_grown=1,
                    attack=(p.get("attack") or 16) + 20,
                    max_hp=(p.get("max_hp") or 130) + 50,
                    hp=min((p.get("max_hp") or 130) + 50, (p.get("hp") or 0) + 50)
                )
        await callback.message.answer(
            f"🎉 Ребёнок <b>{u['child_name']}</b> вырос!\nОба родителя получили +20 атаки и +50 HP!",
            parse_mode="HTML"
        )
    else:
        await update_user(callback.from_user.id, child_exp=new_exp, child_age=new_age, child_hunger=new_hunger)
        if u.get("partner_id"):
            await update_user(u["partner_id"], child_exp=new_exp, child_age=new_age, child_hunger=new_hunger)
        await callback.message.answer(f"📚 +{exp_gain} опыта\nВозраст: {new_age} | Опыт: {new_exp}/100")
    await callback.answer("Готово")

# ====================== ДОМ / ГАРАЖ / БИЗНЕС ======================

@dp.message(F.text == "🏠 Дом")
async def home(message: Message):
    u = await get_user(message.from_user.id)
    if not u:
        return
    level = u.get("house_level") or 0
    h = HOUSES.get(level, HOUSES[0])
    text = f"🏠 <b>{h['name']}</b>\n+{h['hp_bonus']} HP | +{h['energy_bonus']} энергии\nДоход: {h['income']}💰/час\n\n"
    b = InlineKeyboardBuilder()
    if level < 12:
        nxt = HOUSES[level + 1]
        text += f"Следующий: <b>{nxt['name']}</b> — {nxt['price']}💰"
        b.button(text=f"Улучшить ({nxt['price']}💰)", callback_data="up_house")
    else:
        text += "Максимальный уровень!"
    await message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "up_house")
async def up_house(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    level = u.get("house_level") or 0
    if level >= 12:
        return await callback.answer("Максимум")
    nxt = HOUSES[level + 1]
    if (u.get("gold") or 0) < nxt["price"]:
        return await callback.answer("Мало золота!", show_alert=True)
    old = HOUSES[level]
    await update_user(callback.from_user.id,
        gold=u["gold"] - nxt["price"],
        house_level=level + 1,
        max_hp=(u.get("max_hp") or 130) - old["hp_bonus"] + nxt["hp_bonus"],
        max_energy=(u.get("max_energy") or 80) - old["energy_bonus"] + nxt["energy_bonus"]
    )
    await callback.answer(f"Дом → {nxt['name']}")
    await callback.message.edit_text(f"✅ Теперь: <b>{nxt['name']}</b>", parse_mode="HTML")

@dp.message(F.text == "🚗 Гараж")
async def garage(message: Message):
    u = await get_user(message.from_user.id)
    text = "🚗 <b>Гараж</b>\n\n"
    b = InlineKeyboardBuilder()
    current = u.get("vehicle") or "none"
    for vid, v in VEHICLES.items():
        mark = " ✅" if current == vid else ""
        text += f"• {v['name']} — {v['price']}💰 (+{v['atk_bonus']} атк){mark}\n"
        if vid != "none" and current != vid:
            b.button(text=f"Купить {v['name']}", callback_data=f"buyv_{vid}")
    b.adjust(1)
    await message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data.startswith("buyv_"))
async def buy_vehicle(callback: CallbackQuery):
    vid = callback.data[5:]
    v = VEHICLES.get(vid)
    if not v:
        return await callback.answer("Ошибка")
    u = await get_user(callback.from_user.id)
    if (u.get("gold") or 0) < v["price"]:
        return await callback.answer("Мало золота!", show_alert=True)
    await update_user(callback.from_user.id, gold=u["gold"] - v["price"], vehicle=vid)
    await callback.answer(f"Куплено: {v['name']}")

@dp.message(F.text == "💼 Бизнес")
async def business(message: Message):
    u = await get_user(message.from_user.id)
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT business_id FROM user_businesses WHERE user_id=?", (u["user_id"],)) as cur:
            owned = [r[0] for r in await cur.fetchall()]
    total = sum(BUSINESSES[b]["income"] for b in owned if b in BUSINESSES)
    text = "💼 <b>Бизнес</b>\n\n"
    for bid in owned:
        if bid in BUSINESSES:
            text += f"• {BUSINESSES[bid]['name']} (+{BUSINESSES[bid]['income']}/час)\n"
    text += f"\nДоход: <b>{total}💰/час</b>\n"

    last_str = u.get("last_business")
    hours = 0
    if last_str:
        try:
            last = datetime.fromisoformat(last_str)
            hours = max(0, int((datetime.now() - last).total_seconds() // 3600))
        except:
            pass

    b = InlineKeyboardBuilder()
    if hours > 0 and total > 0:
        text += f"Можно собрать: <b>{hours * total}💰</b>\n"
        b.button(text=f"💰 Собрать {hours * total}", callback_data="collect_b")
    for bid, bus in BUSINESSES.items():
        if bid not in owned:
            b.button(text=f"{bus['name']} ({bus['price']}💰)", callback_data=f"buyb_{bid}")
    b.adjust(1)
    await message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "collect_b")
async def collect_b(callback: CallbackQuery):
    u = await get_user(callback.from_user.id)
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT business_id FROM user_businesses WHERE user_id=?", (u["user_id"],)) as cur:
            owned = [r[0] for r in await cur.fetchall()]
    total = sum(BUSINESSES[b]["income"] for b in owned if b in BUSINESSES)
    last_str = u.get("last_business")
    hours = 0
    if last_str:
        try:
            last = datetime.fromisoformat(last_str)
            hours = int((datetime.now() - last).total_seconds() // 3600)
        except:
            pass
    if hours < 1 or total == 0:
        return await callback.answer("Нечего собирать")
    earned = hours * total
    await update_user(callback.from_user.id, gold=(u.get("gold") or 0) + earned, last_business=datetime.now().isoformat())
    await callback.answer(f"+{earned}💰")
    await callback.message.edit_text(f"✅ Собрано <b>{earned}💰</b>", parse_mode="HTML")

@dp.callback_query(F.data.startswith("buyb_"))
async def buy_b(callback: CallbackQuery):
    bid = callback.data[5:]
    bus = BUSINESSES.get(bid)
    if not bus:
        return await callback.answer("Ошибка")
    u = await get_user(callback.from_user.id)
    if (u.get("gold") or 0) < bus["price"]:
        return await callback.answer("Мало золота!", show_alert=True)
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR IGNORE INTO user_businesses (user_id, business_id) VALUES (?, ?)", (u["user_id"], bid))
        await db.commit()
    await update_user(callback.from_user.id, gold=u["gold"] - bus["price"])
    await callback.answer(f"Куплен: {bus['name']}")

# ====================== МАГАЗИН ======================

@dp.message(F.text == "🛒 Магазин")
async def shop_menu(message: Message):
    b = InlineKeyboardBuilder()
    b.button(text="🔫 Оружие", callback_data="shop_weapon")
    b.button(text="🦺 Броня", callback_data="shop_armor")
    b.button(text="💊 Расходники", callback_data="shop_consumable")
    b.adjust(1)
    await message.answer("🛒 Выбери раздел:", reply_markup=b.as_markup())

@dp.callback_query(F.data.startswith("shop_"))
async def shop_cat(callback: CallbackQuery):
    cat = callback.data.split("_")[1]
    if cat == "back":
        b = InlineKeyboardBuilder()
        b.button(text="🔫 Оружие", callback_data="shop_weapon")
        b.button(text="🦺 Броня", callback_data="shop_armor")
        b.button(text="💊 Расходники", callback_data="shop_consumable")
        b.adjust(1)
        await callback.message.edit_text("🛒 Выбери раздел:", reply_markup=b.as_markup())
        return

    titles = {"weapon": "🔫 Оружие", "armor": "🦺 Броня", "consumable": "💊 Расходники"}
    b = InlineKeyboardBuilder()
    text = f"<b>{titles.get(cat, cat)}</b>\n\n"
    for iid, item in SHOP.items():
        if item["type"] == cat:
            text += f"<b>{item['name']}</b> — {item['price']}💰\n{item['desc']}\n\n"
            b.button(text=f"{item['name']} ({item['price']}💰)", callback_data=f"buy_{iid}")
    b.button(text="⬅️ Назад", callback_data="shop_back")
    b.adjust(1)
    await callback.message.edit_text(text, reply_markup=b.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data.startswith("buy_"))
async def buy_item(callback: CallbackQuery):
    iid = callback.data[4:]
    item = SHOP.get(iid)
    if not item:
        return await callback.answer("Товар не найден")
    u = await get_user(callback.from_user.id)
    if (u.get("gold") or 0) < item["price"]:
        return await callback.answer("Мало золота!", show_alert=True)
    await update_user(callback.from_user.id, gold=u["gold"] - item["price"])
    await add_item(callback.from_user.id, iid)
    await callback.answer(f"Куплено: {item['name']}")

@dp.message(F.text == "🎒 Инвентарь")
async def inv(message: Message):
    items = await get_inventory(message.from_user.id)
    if not items:
        return await message.answer("Инвентарь пуст")
    text = "🎒 <b>Инвентарь</b>\n\n"
    b = InlineKeyboardBuilder()
    for i in items:
        it = SHOP.get(i["item_id"])
        if not it:
            continue
        text += f"• {it['name']} ×{i['quantity']}\n"
        if it["type"] in ("weapon", "armor"):
            b.button(text=f"Экип. {it['name']}", callback_data=f"eq_{i['item_id']}")
        else:
            b.button(text=f"Исп. {it['name']}", callback_data=f"use_{i['item_id']}")
    b.adjust(1)
    await message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data.startswith("eq_"))
async def equip(callback: CallbackQuery):
    iid = callback.data[3:]
    item = SHOP.get(iid)
    if not item:
        return await callback.answer("Предмет не найден")
    u = await get_user(callback.from_user.id)

    if item["type"] == "weapon":
        if u.get("weapon"):
            await add_item(callback.from_user.id, u["weapon"])
        if not await remove_item(callback.from_user.id, iid):
            return await callback.answer("Нет предмета", show_alert=True)
        await update_user(callback.from_user.id, weapon=iid)
        await callback.answer(f"Оружие: {item['name']}")
    elif item["type"] == "armor":
        if u.get("armor"):
            await add_item(callback.from_user.id, u["armor"])
        if not await remove_item(callback.from_user.id, iid):
            return await callback.answer("Нет предмета", show_alert=True)
        await update_user(callback.from_user.id, armor=iid)
        await callback.answer(f"Броня: {item['name']}")

@dp.callback_query(F.data.startswith("use_"))
async def use_it(callback: CallbackQuery):
    iid = callback.data[4:]
    item = SHOP.get(iid)
    if not item or item["type"] != "consumable":
        return await callback.answer("Нельзя")
    if not await remove_item(callback.from_user.id, iid):
        return await callback.answer("Нет предмета", show_alert=True)
    u = await get_user(callback.from_user.id)
    upd = {}
    msg = []
    if "heal" in item:
        upd["hp"] = min(u.get("max_hp", 130), (u.get("hp") or 0) + item["heal"])
        msg.append(f"+{item['heal']}HP")
    if "energy" in item:
        upd["energy"] = min(u.get("max_energy", 80), (u.get("energy") or 0) + item["energy"])
        msg.append(f"+{item['energy']}⚡")
    if upd:
        await update_user(callback.from_user.id, **upd)
    await callback.answer(" | ".join(msg) if msg else "OK")

@dp.message(F.text == "🗺️ Локации")
async def locs(message: Message):
    u = await get_user(message.from_user.id)
    b = InlineKeyboardBuilder()
    for lid, loc in LOCATIONS.items():
        st = "✅" if (u.get("level") or 1) >= loc["min_lvl"] else f"🔒{loc['min_lvl']}"
        b.button(text=f"{loc['name']} {st}", callback_data=f"go_{lid}")
    b.adjust(1)
    await message.answer("Локации:", reply_markup=b.as_markup())

@dp.callback_query(F.data.startswith("go_"))
async def go(callback: CallbackQuery):
    lid = callback.data[3:]
    u = await get_user(callback.from_user.id)
    loc = LOCATIONS.get(lid)
    if not loc:
        return await callback.answer("Нет такой локации")
    if (u.get("level") or 1) < loc["min_lvl"]:
        return await callback.answer(f"Нужен {loc['min_lvl']} уровень", show_alert=True)
    await update_user(callback.from_user.id, location=lid)
    await callback.message.edit_text(f"Ты в <b>{loc['name']}</b>", parse_mode="HTML")
    await callback.answer()

@dp.message(F.text == "🎁 Ежедневка")
async def daily(message: Message):
    u = await get_user(message.from_user.id)
    now = datetime.now()
    if u.get("last_daily"):
        try:
            last = datetime.fromisoformat(u["last_daily"])
            if now - last < timedelta(hours=20):
                left = timedelta(hours=20) - (now - last)
                h = int(left.total_seconds() // 3600)
                m = int((left.total_seconds() % 3600) // 60)
                return await message.answer(f"Ещё рано. Через {h}ч {m}м")
        except:
            pass
    g = random.randint(180, 400)
    c = random.randint(6, 14)
    await update_user(message.from_user.id,
                      gold=(u.get("gold") or 0) + g,
                      crystals=(u.get("crystals") or 0) + c,
                      last_daily=now.isoformat())
    await message.answer(f"🎁 +{g}💰 +{c}💎")

@dp.message(F.text == "🏆 Топ")
async def top(message: Message):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT name, level, kills, bosses_killed, pvp_wins FROM users ORDER BY level DESC, exp DESC LIMIT 15"
        ) as cur:
            rows = await cur.fetchall()
    text = "🏆 <b>Топ</b>\n\n"
    for i, r in enumerate(rows, 1):
        m = ["🥇", "🥈", "🥉"][i-1] if i <= 3 else f"{i}."
        text += f"{m} {r['name']} — {r['level']} lvl | ☠️{r['kills'] or 0} | 👑{r['bosses_killed'] or 0}\n"
    await message.answer(text, parse_mode="HTML")

@dp.message(F.text == "ℹ️ Помощь")
async def help_cmd(message: Message):
    me = await bot.get_me()
    text = (
        "☢️ <b>Рейдеры Убежища</b>\n\n"
        "• ⚔️ Бои и 👑 Боссы\n"
        "• 🗺️ 8 локаций\n"
        "• 🏠 Дом (до 11 уровня)\n"
        "• 🚗 Машины\n"
        "• 💼 Бизнес (пассивный доход)\n"
        "• 🛒 Магазин по разделам\n"
        "• 🗡️ PvP: пошаговые дуэли\n"
        "• 💍 Семья + ребёнок, развод\n"
        "• 🏦 Банк: депозит, снятие, переводы\n"
        "• 🎰 Казино: рулетка, мины, блэкджек, орёл и решка\n"
        "• 🂡 Дурак: за одним столом 2–6 игроков\n"
        "• 🛡️ Кланы, территории и войны кланов\n\n"
        f"Рефка:\n<code>https://t.me/{me.username}?start={message.from_user.id}</code>"
    )
    await message.answer(text, parse_mode="HTML")

# ====================== АДМИН-КОМАНДЫ ======================

@dp.message(Command("give"))
async def give(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        parts = message.text.split()
        uid = int(parts[1])
        amount = int(parts[2])
        u = await get_user(uid)
        if u:
            await update_user(uid, gold=(u.get("gold") or 0) + amount)
            await message.answer(f"✅ Выдано {amount} золота игроку {uid}")
        else:
            await message.answer("Игрок не найден")
    except:
        await message.answer("Использование: /give ID количество\nПример: /give 7961384475 50000")

@dp.message(Command("crystals"))
async def give_crystals(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        parts = message.text.split()
        uid = int(parts[1])
        amount = int(parts[2])
        u = await get_user(uid)
        if u:
            await update_user(uid, crystals=(u.get("crystals") or 0) + amount)
            await message.answer(f"✅ Выдано {amount} кристаллов игроку {uid}")
        else:
            await message.answer("Игрок не найден")
    except:
        await message.answer("Использование: /crystals ID количество\nПример: /crystals 7961384475 100")

@dp.message(Command("setlevel"))
async def set_level(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        parts = message.text.split()
        uid = int(parts[1])
        level = int(parts[2])
        if level < 1 or level > 200:
            return await message.answer("Уровень от 1 до 200")
        u = await get_user(uid)
        if not u:
            return await message.answer("Игрок не найден")
        house = HOUSES.get(u.get("house_level") or 0, HOUSES[0])
        child_bonus_hp = 50 if u.get("child_grown") else 0
        child_bonus_atk = 20 if u.get("child_grown") else 0
        await update_user(uid,
            level=level,
            exp=0,
            max_hp=130 + (level-1)*22 + house["hp_bonus"] + child_bonus_hp,
            max_energy=80 + (level-1)*4 + house["energy_bonus"],
            attack=16 + (level-1)*5 + child_bonus_atk,
            defense=7 + (level-1)*3,
            hp=130 + (level-1)*22 + house["hp_bonus"] + child_bonus_hp,
            energy=80 + (level-1)*4 + house["energy_bonus"]
        )
        await message.answer(f"✅ Игроку {uid} установлен {level} уровень")
    except:
        await message.answer("Использование: /setlevel ID уровень\nПример: /setlevel 7961384475 50")

@dp.message(Command("giveitem"))
async def give_item(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        parts = message.text.split()
        uid = int(parts[1])
        item_id = parts[2]
        qty = int(parts[3]) if len(parts) > 3 else 1
        if item_id not in SHOP:
            items_list = ", ".join(list(SHOP.keys())[:15]) + "..."
            return await message.answer(f"Предмет не найден.\nПримеры ID: {items_list}")
        u = await get_user(uid)
        if not u:
            return await message.answer("Игрок не найден")
        await add_item(uid, item_id, qty)
        await message.answer(f"✅ Выдано {SHOP[item_id]['name']} ×{qty} игроку {uid}")
    except:
        await message.answer(
            "Использование: /giveitem ID предмет количество\n"
            "Пример: /giveitem 7961384475 stimpack 10\n"
            "Пример: /giveitem 7961384475 plasma_rifle 1"
        )

@dp.message(Command("heal"))
async def heal(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    u = await get_user(message.from_user.id)
    if u:
        await update_user(message.from_user.id, hp=u.get("max_hp", 130), energy=u.get("max_energy", 80))
        await message.answer("✅ Полностью восстановлен")

@dp.message(Command("stats"))
async def stats(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as cur:
            total = (await cur.fetchone())[0]
    await message.answer(f"📊 Всего игроков: {total}")

@dp.message(Command("broadcast"))
async def broadcast(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    text = message.text.replace("/broadcast", "", 1).strip()
    if not text:
        return await message.answer("Использование: /broadcast текст сообщения")
    
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT user_id FROM users") as cur:
            users = await cur.fetchall()
    
    success = 0
    fail = 0
    await message.answer(f"Начинаю рассылку на {len(users)} игроков...")
    
    for (uid,) in users:
        try:
            await bot.send_message(uid, f"📢 <b>Сообщение от админа:</b>\n\n{text}", parse_mode="HTML")
            success += 1
            await asyncio.sleep(0.05)  # чтобы не словить флуд
        except:
            fail += 1
    
    await message.answer(f"✅ Рассылка завершена\nУспешно: {success}\nНе доставлено: {fail}")

@dp.message(Command("take"))
async def take(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        _, uid, amount = message.text.split()
        uid, amount = int(uid), int(amount)
        if amount <= 0:
            raise ValueError
    except ValueError:
        return await message.answer("Использование: /take ID количество")
    u = await get_user(uid)
    if not u:
        return await message.answer("Игрок не найден")
    await update_user(uid, gold=max(0, (u.get("gold") or 0) - amount))
    await message.answer(f"✅ Забрано золото у игрока {uid}. Было {u.get('gold') or 0}")

@dp.message(Command("player"))
async def player_info(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split()
    u = await get_user(int(parts[1])) if len(parts) == 2 and parts[1].isdigit() else None
    if not u:
        return await message.answer("Использование: /player ID")
    clan = await clans.clan_of(u["user_id"])
    await message.answer(
        f"{u.get('name')} (@{u.get('username') or '—'})\n"
        f"Уровень {u.get('level')}, золото {u.get('gold')}, в банке {u.get('bank') or 0}, кристаллы {u.get('crystals')}\n"
        f"Клан: {clan['name'] if clan else 'нет'}"
    )

@dp.message(Command("admin"))
@dp.message(F.text == ADMIN_BUTTON)
async def admin_help(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    text = (
        "🔧 <b>Админ-команды</b>\n\n"
        "/give ID количество — выдать золото\n"
        "/crystals ID количество — выдать кристаллы\n"
        "/setlevel ID уровень — установить уровень\n"
        "/giveitem ID предмет кол-во — выдать предмет\n"
        "/heal — полностью восстановить себя\n"
        "/stats — количество игроков\n"
        "/broadcast текст — рассылка всем\n"
        "/player ID — информация об игроке\n"
        "/take ID количество — забрать золото\n"
        "/clans — список кланов с номерами\n"
        "/clangold номер сумма — добавить золото в казну клана\n"
        "/delclan номер — удалить клан\n"
        "/freeland номер — освободить территорию\n"
        "/admin — этот список\n\n"
        "<b>Примеры предметов:</b>\n"
        "stimpack, super_stim, energy_drink,\n"
        "plasma_rifle, gauss_rifle, minigun,\n"
        "power_armor, t51, x01, enclave"
    )
    await message.answer(text, parse_mode="HTML")

ADMIN_COMMANDS = {
    "admin": "Все админ-команды", "give": "Выдать золото: ID сумма", "take": "Забрать золото: ID сумма",
    "crystals": "Выдать кристаллы: ID сумма", "setlevel": "Уровень: ID уровень",
    "giveitem": "Предмет: ID предмет кол-во", "heal": "Восстановить себя", "player": "Игрок: ID",
    "stats": "Число игроков", "broadcast": "Рассылка: текст", "clans": "Список кланов",
    "clangold": "Казна клана: номер сумма", "delclan": "Удалить клан: номер", "freeland": "Освободить территорию: номер",
}

async def set_admin_commands():
    """Подсказки по кнопке «/» в Telegram — только в чате админа."""
    commands = [BotCommand(command=c, description=d) for c, d in ADMIN_COMMANDS.items()]
    for admin in ADMIN_IDS:
        try:
            await bot.set_my_commands(commands, scope=BotCommandScopeChat(chat_id=admin))
        except Exception:
            logger.warning("Не удалось задать команды админу %s", admin)

async def background():
    """Раз в минуту: проценты по вкладам, доход территорий, бои кланов."""
    while True:
        try:
            await accrue_interest(int(time.time()))
            await clans.clan_tick(bot)
        except Exception:
            logger.exception("Ошибка фоновой задачи")
        await asyncio.sleep(60)

async def main():
    await init_db()
    await set_admin_commands()
    task = asyncio.create_task(background())
    logger.info("Бот запущен успешно")
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()

if __name__ == "__main__":
    asyncio.run(main())
