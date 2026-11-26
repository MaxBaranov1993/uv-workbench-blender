# UV Workbench — UV Toolkit, marking menus и горячие клавиши Maya в Blender

Аддон для **Blender 5.3**, который переносит в Blender привычную работу из Maya 2026:

- **UV Toolkit** — боковая панель UV Editor с командами Maya: выделение, пиннинг, проекции, Cut/Sew, Unfold/Optimize, выравнивание, Stack/Orient, texel density и другие;
- **marking menus** — радиальные меню на ПКМ, Shift+ПКМ и Ctrl+ПКМ с тем же содержимым и жестами, что в Maya;
- **горячие клавиши Maya** — навигация Alt+мышь, F / Shift+F, изоляция, F8–F12, 1–7, привязки X/C/V, Z/Shift+Z и т. д. Клавиши Blender **G / R / S, E, A, L** оставлены как в Blender;
- **Anchor Point и Origin** — точная расстановка UV-шеллов относительно друг друга и выбранной точки.

![Marking menu в 3D: ПКМ по объекту и подменю UV Sets](docs/images/3d-rmb-cascade.png)

> Аддон не связан с Autodesk. Названия пунктов повторяют меню Maya, чтобы руки работали по памяти; расчёты (Unfold, Optimize, Layout и др.) выполняют алгоритмы Blender, поэтому результат может отличаться от Maya.

## Установка

1. Скачайте **UV-Workbench-Blender.zip** со страницы [Releases](../../releases/latest).
2. В Blender: **Edit → Preferences → Add-ons → ⌄ → Install from Disk…**, выберите архив.
3. Включите **UV Workbench** в списке аддонов.
4. Перезапустите Blender (нужно после обновления аддона, иначе Blender продолжит работать со старым кодом).

Требуется Blender 5.3. Если у вас включено **Preferences → Input → Emulate Numpad**, цифры 1–7 и клавиши − / = работают как в Maya; после переключения этой настройки нажмите **F3 → Reload Scripts**.

## Быстрый старт

1. Выделите меш и перейдите в **Edit Mode**.
2. Откройте рабочую область **UV Editing** — вкладка **UV Workbench** в боковой панели UV Editor (N) открывается сама.
3. Нажмите **ПКМ** в 3D-виде или UV Editor — откроется marking menu. Тяните к пункту и отпустите, или кликните без движения: меню останется открытым и пункт выбирается кликом.
4. Все клавиши Maya выключаются одним флажком **Maya Hotkeys** (N → Mesh Workbench или UV Workbench → Workbench Options), marking menus — флажком **Right-click Marking Menus**.

## Что работает

### Marking menus в 3D-виде

Содержимое и позиции пунктов перенесены из MEL-скриптов Maya 2026 (`dagMenuProc`, `contextPolyTools*MM`, `polyConvertMM`).

| ПКМ по объекту | Shift+ПКМ (инструменты по выделению) |
| --- | --- |
| ![ПКМ](docs/images/3d-rmb-object.png) | ![Shift+ПКМ](docs/images/3d-shift-rmb-tools.png) |
| **Ctrl+ПКМ (конвертация выделения)** | **Жест: ПКМ → UV ▸ → подменю** |
| ![Ctrl+ПКМ](docs/images/3d-ctrl-rmb-convert.png) | ![UV-подменю](docs/images/3d-rmb-uv-submenu.png) |

Как в Maya:

- зажмите кнопку, потяните к пункту и отпустите; быстрый рывок тоже работает;
- до 8 радиальных пунктов, под ними линейный список; ▸ — подменю, □ — параметры команды;
- жесты цепляются: **ПКМ → вправо (UV ▸) → вниз** = режим UV Shell;
- клик без движения оставляет меню открытым; Esc закрывает;
- каждый пункт — один шаг отмены (Z / Ctrl+Z).

Меню само подстраивается под размер окна: длинный список не перекрывает кольцо, при нехватке места делится на колонки, подменю открывается сбоку от родителя, а в совсем маленьком окне меню целиком сдвигается туда, где помещается (курсор переносится в его центр).

### UV Editor

| ПКМ: компоненты и команды | Shift+ПКМ: инструменты |
| --- | --- |
| ![UV ПКМ](docs/images/uv-rmb.png) | ![UV Shift+ПКМ](docs/images/uv-shift-rmb-tools.png) |

Боковая панель **UV Workbench** повторяет UV Toolkit Maya: режимы Vertex / Edge / Face / UV / Shell, Pick/Marquee/Drag, выделение (Grow/Shrink, по петле, по типу), Pinning, Soft Selection, Transform (Pivot, Origin, Move/Rotate/Scale, Flip), Create (проекции), Cut and Sew, Unfold, Align and Snap, Arrange and Layout, Measure (texel density).

![Панель UV Workbench](docs/images/uv-panel.png)

### Anchor Point и Origin

В ПКМ-меню UV Editor есть два радиальных подменю.

| Anchor Point ▸ | Origin ▸ |
| --- | --- |
| ![Anchor Point](docs/images/uv-anchor-point.png) | ![Origin](docs/images/uv-origin.png) |

- **Anchor Point** — точка рамки выделения, вокруг которой вращают и масштабируют. Направление жеста = точка: вверх — Top, вниз-влево — Bottom Left и т. д. В списке: Center, **Anchor + Origin to Selection Center**, Reset Anchor.
- **Origin** — опорная точка (жёлтый крестик в UV Editor):
  - вверх — Origin туда, где нажата ПКМ; влево — в текущий Anchor; влево-вверх — **в центр выделения**;
  - вправо-вверх — к 2D-курсору; влево-вниз — в 0, 0; вправо-вниз — в центр тайла (0.5, 0.5);
  - вправо — **Move to Origin ▸**: жестом выбирается угол выделения, который встанет точно на Origin;
  - вниз — вращать и масштабировать вокруг Origin.
- **Anchor + Origin to Selection Center** — одним действием: Anchor = Center, Origin и центр вращения/масштаба — в центр рамки выделения.

Пример: выделите шелл A → **Anchor Point → Bottom Left** → **Origin → Origin to Anchor**. Выделите шелл B → **Origin → Move to Origin → Bottom Left**. Нижний левый угол B встанет точно в нижний левый угол A.

Те же команды есть кнопками в панели **Transform** (From Anchor, From Cursor, Anchor → Origin, Pivot at Origin, Origin → Center, Anchor + Origin → Center).

## Горячие клавиши

Раскладка взята из стандартного набора Maya 2026 (`scripts/startup/hotkeySetup.mel`). Справочник отдельным файлом — [HOTKEYS.md](HOTKEYS.md).

### Оставлено из Blender

| Клавиша | Действие |
| --- | --- |
| **G** | Перемещение |
| **R** | Вращение |
| **S** | Масштаб |
| **E** | Экструд |
| **A** | Выделить всё. Также Cmd+A и Ctrl+Shift+A |
| **L** | Выделить связанное под курсором |
| Shift+D | Дублировать и двигать |
| Home | Показать всё |

### Навигация

| Клавиша | Действие |
| --- | --- |
| **Alt + ЛКМ** | Орбита (3D) |
| **Alt + СКМ** | Панорама (3D и UV Editor) |
| **Alt + ПКМ** | Приближение. Тянуть мышь вверх-вниз (3D и UV Editor) |
| **F** | Показать выделенное |
| **Shift+F** | Показать выделенное во всех 3D-видах |
| **Shift+A** | Показать всё во всех 3D-видах |
| **Home** (UV Editor) | Показать всю развёртку |
| **Space** | Развернуть или свернуть окно |
| **Ctrl+1**, **Shift+1**, **Shift+I** | Изолировать выделенное. Повтор возвращает всё |

### Marking menus

| Клавиша | Меню |
| --- | --- |
| **ПКМ** | Компоненты и объект (Vertex, Edge, Face, UV ▸, Object Mode…) |
| **Shift + ПКМ** | Инструменты по выделению (Extrude, Bevel, Merge, Mapping…) |
| **Ctrl + ПКМ** | Конвертация выделения (To Edges ▸, To Faces ▸, Grow, Shrink…) |
| ПКМ → Blender Context Menu | Обычное контекстное меню Blender |

### Режимы компонентов

| Клавиша | Действие |
| --- | --- |
| **F8** | Объект ⇄ компоненты (Edit Mode) |
| **F9 / F10 / F11** | Vertex / Edge / Face |
| **F12** | UV |
| **Alt+F9** | Vertex Face |
| **Alt+F12** | UV Shell |
| **F7** | Multi |
| **Ctrl+F9 … Ctrl+F12** | Конвертировать выделение в вершины / рёбра / грани / UV |

### Выделение

| Клавиша | Действие |
| --- | --- |
| Shift + клик | Переключить выделение элемента |
| **Двойной клик** по ребру | Выделить петлю. С Shift — добавить петлю |
| **Shift + .** ( > ) | Расширить выделение |
| **Shift + ,** ( < ) | Сузить выделение |
| **Ctrl+Shift + .** / **Ctrl+Shift + ,** | Расширить / сузить вдоль петли |
| **Alt+D** | Снять выделение |
| **Ctrl+Shift+I** | Инвертировать выделение |
| **B** | Мягкое выделение (Proportional Editing) вкл/выкл |
| **Q** | Инструмент выделения |
| **W** | Инструмент перемещения (манипулятор) |

### Отображение

| Клавиша | Действие |
| --- | --- |
| **1** | Без сглаживания |
| **2** | Сглаживание с каркасом |
| **3** | Сглаживание (Subdivision, уровень 2) |
| **4** | Каркас |
| **5** | Затенение |
| **6** | Затенение с текстурами |
| **7** | Свет (Material Preview) |
| **− / =** | Уменьшить / увеличить манипулятор (работает и с Emulate Numpad) |

### Привязки (держать клавишу)

| Клавиша | Действие |
| --- | --- |
| **X** | Привязка к сетке |
| **C** | Привязка к рёбрам (кривым) |
| **V** | Привязка к вершинам (точкам) |

В UV Editor X и V включают привязку самого UV Editor (к сетке и к UV-точкам), настройки 3D-вида не трогаются. После отпускания всё возвращается как было.
| **D** | Редактировать pivot: двигается только origin объекта |

### Правка

| Клавиша | Действие |
| --- | --- |
| **Z** | Отменить. Cmd+Z тоже. Каждое действие (Delete, Ctrl+D, пункт marking menu…) — отдельный шаг |
| **Shift+Z** | Повторить |
| **Ctrl+D** / **Cmd+D** | Дублировать на месте |
| **Ctrl+G** / **Cmd+G** | Сгруппировать: новый пустой объект-группа в начале координат |
| **P** | Привязать к последнему выделенному (parent) |
| **Shift+P** | Отвязать (unparent), положение сохраняется |
| **Delete** / **Backspace** | Удалить: вершины и рёбра растворяются, грани удаляются, объекты удаляются |
| **Ctrl+Delete** | Удалить рёбра вместе с вершинами |
| **Ctrl+E** | Экструд, как в Maya. **E** тоже экструд |
| **Ctrl+B** | Фаска (Bevel) |
| **Ctrl+Shift+X** | Multi-Cut (Knife), в Edit Mode |
| **Ctrl+Shift+Q** | Quad Draw (Poly Build), в Edit Mode |
| **Ctrl+A** | Свойства объекта (аналог Attribute Editor) |
| **Alt+V** | Воспроизвести анимацию |

### Скрыть и показать

| Клавиша | Действие |
| --- | --- |
| **H** или **Ctrl+H** | Скрыть выделенное |
| **Alt+H** | Скрыть невыделенное |
| **Shift+H** / **Ctrl+Shift+H** | Показать скрытое |
| **Ctrl+Alt+H** | Показать все компоненты (Edit Mode) |

### UV Editor

| Клавиша | Действие |
| --- | --- |
| **F9 / F10 / F11 / F12** | Vertex / Edge / Face / UV |
| **Alt+F12** | UV Shell |
| Ctrl / Ctrl+Shift при выборе режима | Конвертировать / периметр |
| **Ctrl+L** | Layout |
| **Ctrl+Shift+X** | Create UV Shell |
| **Shift + . / Shift + ,** | Расширить / сузить выделение |
| **Q / W** | Инструмент выделения / перемещения |
| **A** | Выделить всё. Cmd+A тоже |
| **Home** | Показать всю развёртку |

### Что из Maya не перенесено и почему

| Maya | Причина |
| --- | --- |
| E (вращение) и R (масштаб) | Оставлены Blender: E — экструд, R — вращение |
| S (ключ анимации), Shift+W/E/R (ключи) | S оставлен как масштаб. Ключи ставятся через I, как в Blender |
| G (повторить последнее) | G оставлен как перемещение. Повтор в Blender — Shift+R |
| A (показать всё) | A оставлен как «выделить всё». Показать всё — Home или Shift+A |
| Space (удержание — hotbox) | Hotbox не перенесён. Короткое нажатие разворачивает окно |
| T, Y, J, [ ], Alt+Z/Y, клавиши Hypershade и Node Editor | В Blender нет прямых аналогов |

Заменённые стандартные клавиши Blender:
- Z (меню шейдинга) → режимы 4–7;
- X (меню удаления) → Delete;
- Shift+A (меню Add) → Shift+ПКМ без выделения (создание примитивов);
- Alt+ЛКМ (петля) → двойной клик;
- 1/2/3 (режимы выделения) → F9/F10/F11;
- Q (быстрое меню);
- W (смена инструмента выделения);
- D (аннотации);
- B (рамка) → Q;
- Space (воспроизведение) → Alt+V;
- Ctrl+A (Apply) → ПКМ → Actions → Freeze Transformations;
- Ctrl+G (коллекции);
- P;
- H/Alt+H/Shift+H — как в Maya.

## Настройки

| Флажок | Где | Что делает |
| --- | --- | --- |
| **Maya Hotkeys** | N → Mesh Workbench / UV Workbench → Workbench Options | Включает клавиши Maya. Выключите — вернётся раскладка Blender |
| **Right-click Marking Menus** | там же | ПКМ / Shift+ПКМ / Ctrl+ПКМ открывают marking menus. Обычное контекстное меню Blender — пункт **Blender Context Menu** в ПКМ-меню |
| **UV Workbench Mouse** | UV Workbench → Workbench Options | Режимы выделения, ограничения и порядок кликов в UV Editor как в Maya |

## Иконки Maya (необязательно)

Публичная версия показывает в панели текстовые кнопки и иконки Blender. Если у вас есть лицензионная Maya, можно поставить оригинальные иконки UV Toolkit: выгрузите их из своей Maya командой `resourceManager -saveAs` и положите PNG в папку `uv_workbench/icons/maya` установленного аддона. Список нужных имён — в `uv_workbench/icons.py`. Эти иконки — графика Autodesk, поэтому в репозиторий они не входят.

## Тесты

Автотесты запускаются в фоне:

```
Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_shells.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_all_actions.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_marking_menus.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_anchor_origin.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_hotkeys.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_performance.py
```

Проверки в живом окне (открывают отдельное окно Blender и имитируют мышь и клавиатуру):

```
Blender --factory-startup --enable-event-simulate --python tests/gui_marking_menus.py -- OUTPUT_DIR
Blender --factory-startup --enable-event-simulate --python tests/gui_anchor_selection.py -- OUTPUT_DIR
Blender --enable-event-simulate --python tests/gui_maya_keys.py -- OUTPUT_DIR
```

## Ограничения

- Unfold, Optimize, Layout и проекции считаются алгоритмами Blender — координаты могут отличаться от Maya.
- Hotbox (удержание Space) не перенесён: короткое нажатие Space разворачивает окно.
- Клавиши Maya без аналогов в Blender (T, Y, J, [ ], клавиши Hypershade и Node Editor) не назначены.
- Если окно уже кольца с длинными подписями (например, подменю Origin в очень узком UV Editor), край крайней подписи может обрезаться на несколько пикселей.

Подробный справочник по всем командам и отличиям от Maya — [docs/REFERENCE.md](docs/REFERENCE.md).
