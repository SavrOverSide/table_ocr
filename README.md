CLI-утилита: **DocStrange (cloud) → строгий JSON по таблице**.  
Парсит HTML-таблицу, возвращаемую DocStrange, корректно обрабатывает `rowspan/colspan`, вырезает служебные колонки («Технические требования»), извлекает значения по строкам и, при необходимости, **дочитывает «Шифр операций»** непосредственно с исходного изображения через **OpenCV + Tesseract**.

> Вход: изображение или PDF.  
> Выход: список колонок с их кодом, названием и наборами значений по строкам.

---

## Возможности

- Надёжный парсинг заголовка таблицы (THEAD) c `rowspan/colspan`. 
- Отбрасывание нерелевантных столбцов (например, «Технические требования»).
- Извлечение правой части таблицы и сборка «строгого» JSON. 
- **Опционально:** чтение «Шифр операций» с изображения по колонкам (CLAHE, морфология, выделение линий, Tesseract). 
- Лёгкая нормализация «знаков» (например, `см.п.10`, `см.п.5`, `+`, `с`). 
- Сохранение сырого HTML DocStrange для отладки. 

---

## Установка

### 1) Системные зависимости
- **Tesseract OCR** (для чтения цифр «Шифр операций»)  
- **OpenCV** (ставится через pip как `opencv-python`)  
- На Debian/Ubuntu:
 
  sudo apt-get update
  sudo apt-get install -y tesseract-ocr libgl1
Язык Tesseract: достаточно eng, т.к. распознаются только цифры.

2) Python-зависимости
Создай requirements.txt (пример ниже) и установи:


python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
Пример requirements.txt:



beautifulsoup4
lxml
pandas
Pillow
numpy
opencv-python
pytesseract
docstrange    # клиент для DocStrange cloud (DocumentExtractor)
Библиотека docstrange должна предоставлять DocumentExtractor для запроса в облако DocStrange. Укажи нужную версию/источник согласно вашей установке. docstrange_to_target_json

Быстрый старт
Получи API-ключ DocStrange и выставь переменную окружения:


export DOCSTRANGE_API_KEY=xxxxx
Запусти:


python docstrange_to_target_json.py \
  --input table.jpg \
  --out table.json \
  --codes-from-image
Что произойдёт:

Изображение (или PDF) уйдёт в DocStrange cloud → вернётся HTML. docstrange_to_target_json

Скрипт распарсит заголовок/тело таблицы и соберёт JSON (см. ниже). docstrange_to_target_json

Если задан --codes-from-image, по колонкам будет прочитан «Шифр операций» непосредственно с исходного изображения (цифры). docstrange_to_target_json

Параметры CLI

-i, --input            Путь к входному файлу (изображение/PDF). По умолчанию: table.jpg
-o, --out              Путь к выходному JSON. По умолчанию: table.json
--api-key              API-ключ DocStrange (иначе используется DOCSTRANGE_API_KEY из окружения)
--meta-cols            Сколько левых колонок объединяются в имя строки (default: 4)
--max-pixels           Даунскейл изображения до W*H <= max_pixels (0 = без сжатия, default: 0)
--save-html            Путь для сохранения сырого HTML результата DocStrange (опционально)
--codes-from-image     Включить чтение «Шифр операций» с исходного изображения
docstrange_to_target_json

Формат результата (пример)

[
  {
    "code": "123",
    "name": "Наименование операции",
    "rows": [
      {"row": "Раздел | Подраздел | Пункт | Подпункт", "value": "см.п.10"},
      {"row": "Ещё строка слева", "value": "+"}
    ]
  },
  {
    "code": "124",
    "name": "Другая операция",
    "rows": [
      {"row": "Раздел | ...", "value": "с"},
      {"row": "Ещё строка", "value": ""}
    ]
  }
]
code — считан с исходного изображения (если включено --codes-from-image, иначе пустая строка).

name — финальное имя колонки, собранное из многострочного заголовка (THEAD).

rows[].row — слева объединены meta_cols ячеек в «имя строки».

rows[].value — нормализованное значение из правой части. Короткие «мусорные» токены обрезаются (эвристики). docstrange_to_target_json

Отладка/тонкая настройка
--save-html сохранит HTML DocStrange, удобно для проверки разметки THEAD/TBODY. docstrange_to_target_json

Подбор --meta-cols критичен: от него зависит, где заканчиваются «имена строк» и начинаются данные. По умолчанию 4. docstrange_to_target_json

Колонка «Технические требования» автоматически отбрасывается. Добавить/поменять правило можно в функции формирования колонок. docstrange_to_target_json

Если коды читает плохо: проверь резкость, контраст, размер; при необходимости попробуй --max-pixels для даунскейла/ускорения аплоада. docstrange_to_target_json

Лицензия
MIT / Internal 
