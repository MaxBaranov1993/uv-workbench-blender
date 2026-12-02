# UV Workbench

**Рабочий процесс Maya 2026 + RizomUV внутри Blender 5.3** — UV Toolkit, радиальные marking menus, верхняя полка Workbench, Multi-Cut, Merge Shells, UV-группы для трим-шитов, выделение насквозь, пивот по клавише **D** и гибридные горячие клавиши.

![Blender 5.3+](https://img.shields.io/badge/Blender-5.3%2B-orange)
![Version 1.14.5](https://img.shields.io/badge/version-1.14.5-blue)
![Workflow Maya + RizomUV](https://img.shields.io/badge/workflow-Maya%202026%20%2B%20RizomUV-00a896)
![Tests](https://img.shields.io/badge/tests-23%20headless%20%2B%2014%20GUI-brightgreen)

![Marking menu в 3D: ПКМ по объекту и подменю UV Sets](docs/images/3d-rmb-cascade.png)

> Аддон полностью автономен — **Autodesk Maya и RizomUV не требуются**. Названия и раскладка команд повторяют Maya и RizomUV, чтобы руки работали по мышечной памяти, а расчёты выполняются нативно внутри Blender. Аддон не связан с Autodesk или Rizom-Lab.

---

## Содержание

- [Обзор возможностей](#обзор-возможностей)
- [Установка](#установка)
- [Быстрый старт](#быстрый-старт)
- [Верхняя полка Workbench и Mesh Workbench](#верхняя-полка-workbench-и-mesh-workbench)
- [Marking menus в 3D-виде](#marking-menus-в-3d-виде)
- [Multi-Cut как в Maya](#multi-cut-как-в-maya)
- [Выделение и пивот как в Maya (3D-вид)](#выделение-и-пивот-как-в-maya-3d-вид)
- [UV Editor и UV Toolkit](#uv-editor-и-uv-toolkit)
- [UV-группы (трим-шиты) и инструменты RizomUV](#uv-группы-трим-шиты-и-инструменты-rizomuv)
- [Mapping (проекции) как в Maya](#mapping-проекции-как-в-maya)
- [UV QA перед экспортом](#uv-qa-перед-экспортом)
- [Anchor Point и Origin](#anchor-point-и-origin)
- [Горячие клавиши](#горячие-клавиши)
- [Настройки и иконки](#настройки-и-иконки)
- [Что нового в 1.14.1](#что-нового-в-1141)
- [Тесты](#тесты)
- [Ограничения и документация](#ограничения-и-документация)

---

## Обзор возможностей

| Направление | Что внутри аддона |
| --- | --- |
| **Maya 2026 — моделинг и интерфейс** | Радиальные **marking menus** (`ПКМ`, `Shift+ПКМ`, `Ctrl+ПКМ`), верхняя полка **P62 Assets** (`Delete History`, `Non-Deformer History`, `Reset`/`Freeze`, `Center`/`Bake Pivot`, `Set to Face`, `Contiguous Edges`, `To Edge Perimeter`), **Multi-Cut** с петлями и `Edge Flow`, **Edit Edge Flow**, **Merge Edge Tool**, **Reorder / Transfer Vertex Order**, **Booleans Slice / Hole Punch / Cut Out**, **Select Same Geometry**, **Merge Shells**. |
| **Maya 2026 — выделение, пивот, хоткеи** | Рамка и лассо **насквозь** без X-Ray, кисть выделения **Tab** (Drag select), единые модификаторы **Shift** (toggle) / **Ctrl** (remove) / **Ctrl+Shift** (add) в 3D и UV Editor, **Edit Pivot по зажатой D** (Object, Edit и UV), **D+ПКМ** меню пивота, навигация `Alt+мышь`, `F`/`Shift+F`, `1–7`, `F7–F12`, привязки `X/C/V`, `Z`/`Shift+Z`. |
| **Maya 2026 — UV Toolkit и проекции** | Полная боковая панель **UV Workbench** (Vertex/Edge/Face/UV/Shell, Pinning, Soft Selection с разделением `Volume` 3D и `Global` 2D UV, Transform, Cut/Sew, Unfold/Optimize, Align/Snap, Stack/Orient, Texel Density), точные проекции **Planar X/Y/Z, Cylindrical, Spherical, Automatic, Best Plane, Camera/Normal-Based**, **Anchor Point и Origin**. |
| **RizomUV — трим-шиты и развёртка** | **UV-группы** (регионы трим-шитов и атласов): интерактивный `Draw Region`, `Split into Grid`, `Unfold to Group` с авторазрезом замкнутых колец, `Fit to Group`, `Auto Group` (аналог Hotspot), `Lay Out All Groups`, 6 режимов укладки (`Fit`, `Fill`, `Trim Height`, `Trim Width`, `Pack`, `Move Only`), **Rectify** (Rectangularize), **Straighten + Unfold** (H/V constraints), **Similar Shells**, **Flat Region** (Magic Wand), **UV QA** (Overlaps, UDIM / Outside Tile, Texel Density). |
| **Сохранено из Blender** | Привычные **`G / R / S`** (Move/Rotate/Scale), **`E`** (Extrude), **`A`** (Select All), **`L`** (выделить весь связный кусок под курсором, не останавливаясь на швах), **`Shift+D`**, **`Home`**. Профиль **UV Workbench Only** мгновенно возвращает стандартные клавиши Blender. |

---

## Установка

1. Скачайте **`UV-Workbench-Blender.zip`** со страницы [Releases](../../releases/latest).
2. В Blender откройте **Edit → Preferences → Add-ons → ⌄ → Install from Disk…** и выберите скачанный архив.
3. Включите **UV Workbench** в списке аддонов.
4. Перезапустите Blender (обязательно после обновления поверх старой версии, чтобы очистить кеш модулей).

> **Требования:** Blender **5.3+**. Если у вас включено **Preferences → Input → Emulate Numpad**, клавиши `1–7` и `−` / `=` автоматически работают как в Maya; после переключения этой опции выполните **F3 → Reload Scripts**.

---

## Быстрый старт

1. Выделите меш и перейдите в **Edit Mode** (`F8` или короткий `Tab`).
2. Откройте вкладку **UV Editing** — боковая панель **UV Workbench** (`N`) в UV Editor откроется автоматически (в 3D-виде — вкладка **Mesh Workbench**).
3. Зажмите **ПКМ** в 3D-виде или UV Editor — откроется marking menu. Потяните к нужному пункту и отпустите, либо кликните без движения, чтобы оставить меню открытым и выбрать пункт кликом.
4. Переключайте профиль раскладки в **Keyboard Profile** (`N → Mesh Workbench` или `UV Workbench → Workbench Options`):
   - **Maya Hybrid** — полная раскладка Maya 2026 + `G/R/S/E/A/L` из Blender;
   - **UV Workbench Only** — стандартная клавиатура Blender (панели, marking menus и UV-мышь управляются отдельными переключателями).

---

## Верхняя полка Workbench и Mesh Workbench

![Верхняя полка Workbench и панель Mesh Workbench в 3D-виде](docs/images/3d-shelf-workbench.png)

Под строкой **File / Edit / …** в 3D View отображается верхняя полка инструментов в порядке полки **Maya P62 Assets** (для отображения убедитесь, что в 3D View включено **View → Tool Settings**). Кнопки используют встроенный набор чётких иконок Workbench (`Hist`, `NH`, `Inve`, `RT`, `FT`, `BP` и др.); при наличии локальных иконок Maya в `icons/maya` их можно переключить в настройках. В узком окне полка автоматически сворачивается в компактное меню **Shelf**.

### Инструменты полки

| Кнопка | Назначение |
| --- | --- |
| **Delete History** (`Hist`) | Запекает стек модификаторов выделенных мешей (в Edit Mode — редактируемых мешей) с подтверждением; модификаторы, скрытые во вьюпорте, также корректно учитываются по их viewport-параметрам. |
| **Non-Deformer History** (`NH`) | Применяет поддерживаемые modeling-модификаторы от начала стека до первого деформера или неподдерживаемого модификатора, сохраняя риг и деформеры. |
| **Invert Selection** (`Inve`) | Инвертирует выделение с учётом активного редактора и режима компонентов. |
| **Select Same Geometry** | Выделяет видимые геометрически идентичные копии по образцу (в Object Mode — объекты; в Edit Mode — связные детали внутри редактируемых мешей). Сравнение идёт по форме, размеру и топологии — находит повёрнутые и перемещённые копии с любыми именами и порядком вершин; UV, материалы и модификаторы игнорируются. |
| **Merge Shells** | Сливает пересекающиеся и стыкующиеся вплотную куски одного меша (стены, балки, рамы) в единую чистую оболочку: удаляет внутренние грани, грани стыка «спина к спине» и дубли, режет грани по линиям пересечения и сваривает вершины. Учитывает масштаб объекта (включая FBX `0.01`, допуск касания 0,5 мм), не трогает декали и тонкие карточки, сохраняет UV, материалы, сглаживание, швы и sharp-рёбра. При выделении нескольких мешей сначала объединяет их (Combine). Также доступно через `Shift+ПКМ → Merge Shells`. |
| **Reset Transformations** (`RT`) | Сбрасывает Location, Rotation и Scale для любых выделенных объектов (включая Empty). |
| **Freeze Transformations** (`FT`) | Применяет текущие трансформации (Apply Transforms) для поддерживаемых объектов и сообщает, какие объекты были пропущены. |
| **Center Pivot** | Ставит origin и манипулятор в центр габаритов объекта (на полке — всего объекта, даже если в Edit Mode выделена часть меша). |
| **Bake Pivot** (`BP`) | Переносит origin объекта в позицию и ориентацию 3D Cursor, сохраняя мировые координаты геометрии и дочерних объектов. |
| **Set to Face** | Задаёт плоские нормали (по нормалям граней) для выделенных углов. |
| **Contiguous Edges** | Расширяет выделение по смежным рёбрам (аналог Maya `Select Contiguous Edges`). |
| **To Edge Perimeter** | Выделяет граничный контур (периметр) выделенных граней или области. |

Боковая панель **Mesh Workbench** (`N` в 3D-виде) также содержит быстрые кнопки моделирования (`Combine`, `Separate`, `Smooth`, `Boolean`, `Extrude`, `Bevel`, `Smart Extrude`, `Add Divisions`, `Bridge`, `Multi-Cut`, `Target Weld`, `Connect`, `Quad Draw`), настройки **Cut Snap % / Edge Flow**, компактный блок **UV Groups (Trims)** и панель **Selection and Pivot (Maya)**.

---

## Marking menus в 3D-виде

Содержимое и угловые позиции пунктов перенесены из MEL-скриптов Maya 2026 (`dagMenuProc`, `contextPolyTools*MM`, `polyConvertMM`).

| ПКМ по объекту | Shift+ПКМ (инструменты по выделению) |
| --- | --- |
| ![ПКМ](docs/images/3d-rmb-object.png) | ![Shift+ПКМ](docs/images/3d-shift-rmb-tools.png) |
| **Ctrl+ПКМ (конвертация выделения)** | **Жест: ПКМ → UV ▸ → подменю** |
| ![Ctrl+ПКМ](docs/images/3d-ctrl-rmb-convert.png) | ![UV-подменю](docs/images/3d-rmb-uv-submenu.png) |

**Как работают жесты:**
- Зажмите кнопку мыши, потяните к нужному пункту и отпустите — поддерживаются и быстрые рывки (flicks).
- До 8 радиальных направлений вокруг курсора + линейный список внизу (`▸` — подменю, `□` — окно параметров команды).
- Цепочки жестов работают бесшовно: например, **ПКМ → вправо (`UV ▸`) → вниз** мгновенно включает режим **UV Shell**.
- Клик без движения оставляет меню открытым; `Esc` закрывает; каждое действие — отдельный шаг отмены (`Z` / `Ctrl+Z`).
- Меню адаптируется к размеру окна: длинные списки делятся на колонки, подменю открывается сбоку, а в очень узком окне доступно прокручиваемое меню с кнопкой **Back**.

### Встроенные команды Maya (без аналогов в стандартном Blender)

Реализованы в аддоне (`uv_workbench/mesh_extras.py`):
- **Edit Edge Flow** — выравнивает выделенные петли рёбер по гладкой кривизне между соседними петлями.
- **Merge Edge Tool** — сшивает два выделенных граничных ребра.
- **Reorder Vertices / Transfer Vertex Order** — перенумеровывает вершины по трём соседним вершинам одной грани (Shift-клик по порядку) и переносит порядок вершин на второй меш с той же топологией.
- **Booleans → Slice / Hole Punch / Cut Out** — режет активный меш остальными выделенными, оставляя чистый открытый меш без граней резака и скрывая резаки (как в Maya).
- **Project Curve on Mesh / Split Mesh with Projected Curve** — проецирует кривую на поверхность меша (по направлению взгляда или ближайшей точке) и разрезает меш по этой кривой.
- **Assign Invisible Faces** — скрывает выделенные грани вне Edit Mode и на рендере (атрибут `uvw_invisible` + Geometry Nodes «Invisible Faces»); повтор возвращает видимость.
- **Apply Color** — закрашивает выделенные вершины или грани в активном Color Attribute.
- **Smart Extrude**, **Duplicate Edges**, **Remesh**, **Retopologize**.
- **Примитивы Maya** (`Shift+ПКМ` без выделения): `Pipe`, `Helix`, `Gear`, `Soccer Ball`, `Super Ellipse`, `Type`, `SVG` в дополнение к базовым примитивам.
- **UV-команды из 3D-вида**: `Delete UVs` (схлопывает UV граней в `(0, 0)` для поиска через `Select Unmapped Faces`), `Map UV Border`, `Display Image`, радиальное подменю **Mapping**.

---

## Multi-Cut как в Maya

Вызывается через **`Ctrl+Shift+X`**, **`Shift+ПКМ → W`** или кнопку **Multi-Cut** в панели **Mesh Workbench**.

| Действие | Что делает |
| --- | --- |
| **ЛКМ** по вершине, ребру или грани | Поставить точку разреза; клик по первой точке замыкает контур |
| **Shift + ЛКМ** | Точка на ребре с шагом **Cut Snap %** (по умолчанию 25 %, середина ребра попадает в шаг) |
| **Ctrl + ЛКМ** (на Mac также **Cmd + ЛКМ**) | Вставить петлю рёбер по всему кольцу под курсором |
| **Ctrl + Shift + ЛКМ** | Вставить петлю с шагом **Cut Snap %** |
| **Ctrl + СКМ** | Вставить петлю ровно по центру ребра (50 %) |
| **Ctrl + колёсико** (или `Ctrl + Numpad +/−`) | Количество равномерных петель за один клик |
| **Протяжка ЛКМ мимо меша** | **Slice** — сквозной разрез плоскостью вдоль линии (по выделенным граням или по всему мешу) |
| **СКМ с протяжкой** | Передвинуть последнюю поставленную точку |
| **Backspace / Delete** | Убрать последнюю точку |
| **Enter / Space** | Выполнить разрез; **ПКМ** — выполнить и выйти; **Esc** — сбросить точки, повторно — выйти |

Разрез идёт по поверхности через все грани на пути. Петли идут по кольцу квадов и останавливаются на треугольниках, n-гонах и границах, корректно интерполируя UV, атрибуты, материалы и shape keys. Переключатель **Edge Flow** в Mesh Workbench сразу сажает новые петли на кривизну поверхности. Во время работы инструмента навигация `Alt+мышь` активна, а каждый шаг пишется в историю Undo.

---

## Выделение и пивот как в Maya (3D-вид)

### Выделение насквозь (Marquee / Lasso / Drag)

- **Рамка и лассо выделяют насквозь** в Edit Mode (в инструменте Select Box и при протяжке мимо гизмо в Move / Rotate / Scale) — захватывают все компоненты внутри области, включая обращённые от камеры и скрытые за геометрией, **без включения X-Ray**.
- **Касание граней и рёбер:** грани выделяются, как только рамка их касается (Maya `Select faces with → Whole face`). Флажок **Select Whole Faces** в `Mesh Workbench → Selection and Pivot` переключает режим на попадание центра грани.
- **Обычный клик** по-прежнему выбирает ближайший к камере компонент.
- **Модификаторы Maya (единообразны в 3D и UV Editor):** **Shift** — переключить (toggle), **Ctrl** — убрать, **Ctrl+Shift** — добавить.
- **Camera-Based Selection** (`ПКМ → Camera-Based Selection` или в панели) возвращает выделение только видимых элементов.
- **Кисть Tab** (Maya Drag select): зажмите **Tab** и ведите ЛКМ по компонентам или UV-шеллам (`Shift` — переключить один раз за мазок, `Ctrl` — убрать, `Ctrl+Shift` — добавить). Короткое нажатие `Tab` по-прежнему переключает Edit Mode.

### Пивот по клавише D (Edit Pivot)

Пока пивот не задан вручную, манипулятор стоит в **Bounding Box Center** выделенных компонентов, как в Maya. Удерживайте **D** и кликните по вершине, ребру или грани (под курсором отображается жёлтый маркер):

| Режим | Что делает удержание **D** |
| --- | --- |
| **Object Mode** | Показывает стрелки Move. Клик по компоненту ставит origin и манипулятор в точку, перетаскивание стрелок двигает только origin (привязки `V / C / X` работают). При отпускании **D** восстанавливается предыдущий активный инструмент (Rotate / Scale / Select) и состояние гизмо. |
| **Edit Mode** | Ставит пивот манипулятора **и** origin объекта одновременно с выравниванием осей по компоненту (**Shift+клик** — только позиция, **Ctrl+клик** — только ориентация). Выключите **D Also Moves the Origin**, чтобы двигать только пивот инструмента. |
| **UV Editor** | Перетаскивание ЛКМ при зажатой **D** перемещает **Anchor Point и Origin** вместе (настраивается в `Transform → Hold D Edits`). |

- Пивот сохраняется после отпускания `D` и автоматически **сбрасывается при смене выделения** (флажок **Pin Component Pivot** закрепляет его). Короткое нажатие **D** без клика сразу возвращает манипулятор к выделению; **Esc** отменяет установку.
- 3D Cursor Blender задействуется лишь временно — после сброса его исходная позиция, Pivot Point и Transform Orientation восстанавливаются.

**Меню пивота (`D + ПКМ` или `ПКМ → Pivot ▸`):**

| Направление жеста | Команда |
| --- | --- |
| Вправо | **Center Pivot** — origin и манипулятор в центр габаритов (выделенных компонентов в Edit Mode / объекта в Object Mode) |
| Вниз | **Reset Pivot** — вернуть манипулятор на выделение |
| Вниз-вправо / Вниз-влево | **Reset Pivot Position** / **Reset Pivot Orientation** |
| Вверх | **Pin Component Pivot** |
| Вверх-вправо / Вверх-влево | **Snap Pivot Position** / **Snap Pivot Orientation** |
| Влево | **Bake Pivot** — перенести origin объекта в текущий пивот манипулятора |

---

## UV Editor и UV Toolkit

| ПКМ: компоненты и команды | Shift+ПКМ: инструменты |
| --- | --- |
| ![UV ПКМ](docs/images/uv-rmb.png) | ![UV Shift+ПКМ](docs/images/uv-shift-rmb-tools.png) |

Боковая панель **UV Workbench** повторяет структуру **Maya UV Toolkit**:
- **Selection** — режимы `Vertex / Edge / Face / UV / Shell`, `Pick/Marquee`, `Drag`, `Tweak/Marquee`, Symmetry, Selection/Transform Constraints, `All / Clear / Inverse`, `Loop − / Shrink / Grow / Loop +`;
- **Pinning** — Pin, Pin Tool, Unpin, Unpin All, Invert Pinning;
- **Select By Type** — Back-Facing, Front-Facing, Overlapping, Non-Overlapping, Texture Borders, Unmapped, а также RizomUV-выделения **Similar Shells** и **Flat Region**;
- **Soft Selection** — честный выбор режима спада: **Volume** считает дистанцию в 3D-пространстве модели, **Global** — в 2D UV-пространстве;
- **Transform** — Pivot, Origin, Move / Rotate / Scale, Flip;
- **Create** — проекции Maya (`Planar`, `Cylindrical`, `Spherical`, `Automatic`, `Best Plane`, `Camera/Normal-Based`);
- **Cut and Sew**, **Unfold** (включая `Rectify` и `Straighten + Unfold`), **Align and Snap**, **Arrange and Layout**, **Measure (Texel Density)**, **UV Groups**, **UV QA**.

![Панель UV Workbench](docs/images/uv-panel.png)

---

## UV-группы (трим-шиты) и инструменты RizomUV

![UV-группы для трим-шитов и атласов в UV Editor](docs/images/uv-groups.png)

Встроенный набор инструментов развёртки, выделения и укладки по мотивам **RizomUV** — всё работает нативно в Blender.

### UV-группы (регионы для трим-шитов и атласов)

Группа — это именованный цветной прямоугольник в UV-пространстве (полоса на трим-шите или ячейка атласа, аналог *Island Groups* в RizomUV). Панель находится в **UV Editor → N → UV Workbench → UV Groups** и в компактном виде в **3D View → N → Mesh Workbench → UV Groups (Trims)**.

**Создание и настройка регионов:**
- **Draw Region** — нарисовать прямоугольник прямо поверх UV-холста. Углы прилипают к границам тайла и соседних групп (`Ctrl` — привязка к сетке **Snap Divisions**, `Shift` — свободное рисование).
- **Edit Region** — интерактивная правка областей прямо на UV-холсте:
  - двойные **стрелки на сторонах** (`↔` / `↕`) и **угловые маркеры** меняют размер, перетаскивание внутри двигает область целиком; клик по другой группе переключает её на лету;
  - **магнитная стыковка** к краям тайла, центрам и соседним группам с жёлтыми направляющими линиями (`Ctrl` — сетка, `Shift` — свободно);
  - **Link Borders (`L`)** — двигает общую границу с касающимися соседними группами синхронно, без зазоров и нахлёстов;
  - **Auto Fit (`F`)** — автоматически перераскладывает шеллы группы при изменении её области;
  - **клавиатурные стрелки `← ↑ ↓ →`** — сдвиг области на шаг сетки (`Shift` — ¼ шага, `Ctrl` — правая/верхняя граница, `Alt` — левая/нижняя граница), `Tab` — переключение на следующую группу, `Enter`/`ПКМ` — применить, `Esc` — отменить всё.
- **+** — создать группу по габаритам выделенных UV (или на весь тайл `0–1`).
- **Split into Grid** — нарезать активную группу на строки и столбцы (трим-полосы в один клик).
- **U Min / Max, V Min / Max**, **Redraw**, **From Selection** — точная правка границ.
- **Copy Groups / Paste** — перенос всей разметки трим-шита между сценами и файлами через буфер обмена.

Каждая команда групп (создание, удаление, Split into Grid, Draw / Edit Region, Place on, Fit, Stack, Layout и т. д.) — отдельный шаг Undo и в Edit Mode: отмена (`Ctrl+Z` / `Cmd+Z`, `Z` в раскладке Maya) возвращает и регионы, и UV, повтор возвращает их обратно. Числа, введённые вручную в поля **U Min / Max, V Min / Max**, отдельным шагом не откатываются.

**Укладка геометрии в группы:**

| Команда | Что делает |
| --- | --- |
| **Unfold to Group** | Превращает выделенные грани (в 3D или UV Editor) в отдельный шелл, разворачивает, автоматически выпрямляет квад-сетку (`Rectify`) и укладывает в регион группы. Соседние грани идут одним куском, швы их разделяют; **замкнутое кольцо граней** (вокруг трубы, колонны, рамы) разрезается автоматически по кратчайшему пути, если шва нет. |
| **Fit to Group** | Укладывает выделенные шеллы в регион группы без повторной развёртки. |
| **Auto Group** | Автоматически распределяет каждый шелл в группу с наиболее близкими пропорциями (аналог **Hotspot**). |
| **Lay Out All Groups** | Перераскладывает все шеллы по их назначенным группам (привязка хранится в атрибуте граней `uvw_group`). |
| **Assign / Remove / Select** | Назначить группу без перемещения, снять привязку, выделить все шеллы группы. |

**Режимы укладки (`Fit Mode`):**

| Режим | Поведение |
| --- | --- |
| **Fit** | Шелл целиком помещается в регион с сохранением пропорций |
| **Fill** | Шелл растягивается на всю площадь региона (ровная полоса на трим) |
| **Trim Height** | Горизонтальный трим: занимает высоту региона с сохранением пропорций и может выходить по U на тайлинг |
| **Trim Width** | То же для вертикального трима по ширине |
| **Pack** | Упаковывает несколько шеллов рядом внутри региона без нахлёстов (ячейка атласа) |
| **Stack** | Складывает шеллы ровно друг на друга в якоре региона с единой texel density и без выхода за границы |
| **Layout X / Y / XY** | Раскладывает шеллы с частичным наложением вдоль X (U), Y (V) или по сетке XY строго внутри региона (с сохранением texel density) — соседние модульные стены получают разные участки текстуры (`Anti-Repeat` / `Sequential`, настраиваемые `Scale` и `Step`) |
| **Move Only** | Переносит шеллы в регион без изменения масштаба (сохраняет texel density) |

Дополнительно доступны **Auto Orient** (выпрямление и поворот на 90° для лучшей посадки), **Margin** и **Place on** (привязка к углу, стороне или центру региона). Быстрый вызов **Unfold → Group** вынесен прямо в панель **UV Workbench → Unfold** (с выбором активной группы) и в `Shift+ПКМ → Unfold`, а **Stack / Layout X / Y / XY** — в панель **UV Groups**, `Shift+ПКМ → Layout` и `ПКМ → UV Groups ▸`.

### Инструменты развёртки и выделения RizomUV

- **Rectify** (`Unfold → Rectify`) — выпрямляет квад-шелл в идеальную ортогональную сетку, рассчитывая ширину каждого столбца и высоту каждой строки по реальным длинам рёбер на 3D-модели (сохраняет пропорции и texel density; аналог *Rectangularize*).
- **Straighten + Unfold** (и быстрые кнопки **H** / **V**) — выпрямляет выделенные цепочки рёбер по U или V с сохранением пропорций длин и доразворачивает остальной шелл вокруг них (аналог *Horizontal / Vertical constraint + Unfold*).
- **Similar Shells** (`Select By Type`) — находит все UV-шеллы той же формы по топологии и длинам рёбер (с настраиваемым `Similarity Tolerance`).
- **Flat Region** (`Select By Type`) — расширяет выделение от выбранных граней по соседям, пока угол перегиба меньше порога (аналог *Magic Wand*).

---

## Mapping (проекции) как в Maya

Доступно в **`Shift+ПКМ → Mapping`** в 3D-виде (радиальное подменю) и в **`UV Workbench → Create`**. UV записываются только для выделенных граней активной UV-карты.

- **Planar Map X / Y / Z** и **Planar** — проецируют вдоль мировых осей в системе координат Maya (`Y` — вверх) с растяжкой на `0–1`; опция **Keep Image Ratio** сохраняет пропорции.
- **Cylindrical** и **Spherical** — аналог Maya со Smart Fit (ось `Y` через центр габаритов выделения).
- **Automatic** — раскладывает грани по наборам плоскостей Maya (`4, 5, 6, 8` или `12` плоскостей), собирает связные куски в шеллы единого масштаба и укладывает в `0–1` с заданным **Spacing**.
- **Best Plane** — проецирует на оптимальную плоскость выделения длинной стороной вдоль `U`.
- **Camera-Based** и **Normal-Based** — проекция из текущего 3D View или по средней нормали выделения.

> **Shift-клик** по кнопке проекции открывает окно настроек (ось и `Keep Image Ratio` у Planar, число плоскостей и `Spacing` у Automatic).

---

## UV QA перед экспортом

В Edit Mode откройте **`UV Editor → N → UV Workbench → UV QA`** и нажмите **Scan UVs**. Проверка охватывает активные UV-карты всех редактируемых мешей (включая невыделенные грани; скрытые грани пропускаются):

- **Overlaps** — находит пересечения с ненулевой площадью, включая полностью наложенные друг на друга острова (общая вершина или ребро ошибкой не считаются).
- **Outside Tile** — отмечает острова, выходящие за границы разрешённых тайлов или пересекающие границу между ними (**Image UDIMs** автоматически считывает тайлы активного UDIM-изображения, **Single Tile** позволяет указать тайл вручную).
- **Texel Density** — сверяет плотность каждого острова с целевым значением в `px/unit` и допуском в `%` по реальной площади в мировых единицах и размеру текстуры; вырожденные острова также помечаются.

Кнопки **Select Overlaps**, **Select Outside Tile**, **Select Texel Density** и **Select All Issues** сразу выделяют все проблемные острова целиком (при выключенном UV Sync грани дополнительно выделяются в 3D, чтобы острова появились в UV Editor).

---

## Anchor Point и Origin

| Anchor Point ▸ | Origin ▸ |
| --- | --- |
| ![Anchor Point](docs/images/uv-anchor-point.png) | ![Origin](docs/images/uv-origin.png) |

Для ручной установки зажмите **D** в UV Editor и перетащите точку ЛКМ (`Esc` — отмена). По умолчанию в профиле **Maya Hybrid** клавиша `D` двигает **Anchor Point и Origin вместе** (как единый пивот Maya); в `Transform → Hold D Edits` можно переключить на отдельный режим.

- **Anchor Point** — точка рамки выделения, вокруг которой выполняются вращение и масштаб (направление жеста = точка: вверх — Top, вниз-влево — Bottom Left и т. д.).
- **Origin** — опорная точка (жёлтый крестик в UV Editor):
  - вверх — Origin под курсор ПКМ; влево — в текущий Anchor; влево-вверх — **в центр выделения**;
  - вправо-вверх — к 2D-курсору; влево-вниз — в `(0, 0)`; вправо-вниз — в центр тайла `(0.5, 0.5)`;
  - вправо — **Move to Origin ▸** (жестом выбирается угол выделения, который встанет ровно на Origin);
  - вниз — вращать и масштабировать вокруг Origin.
- **Anchor + Origin to Selection Center** — в одно действие выставляет Anchor = Center, Origin и центр трансформации в центр выделения.

> **Пример выравнивания двух шеллов угол к углу:** выделите шелл A → `Anchor Point → Bottom Left` → `Origin → Origin to Anchor`. Выделите шелл B → `Origin → Move to Origin → Bottom Left` — нижний левый угол B встанет пиксель в пиксель на нижний левый угол A.

---

## Горячие клавиши

Раскладка основана на стандартном наборе Maya 2026 (`scripts/startup/hotkeySetup.mel`). Полная шпаргалка вынесена в [HOTKEYS.md](HOTKEYS.md).

### Оставлено из Blender

| Клавиша | Действие |
| --- | --- |
| **G** / **R** / **S** | Перемещение / Вращение / Масштаб |
| **E** | Экструд |
| **A** | Выделить всё (также `Cmd+A` и `Ctrl+Shift+A`) |
| **L** | Выделить весь связный кусок под курсором (не останавливается на швах); `Shift+L` — снять с куска, `Ctrl+L` — расширить до целых кусков |
| **Shift+D** | Дублировать и двигать |
| **Home** | Показать всё |

### Навигация

| Клавиша | Действие |
| --- | --- |
| **Alt + ЛКМ** | Орбита (3D) |
| **Alt + СКМ** | Панорама (3D и UV Editor) |
| **Alt + ПКМ** | Приближение (тянуть вверх-вниз, 3D и UV Editor) |
| **F** | Показать выделенное (Frame Selected) |
| **Shift+F** / **Shift+A** | Показать выделенное / показать всё во всех 3D-видах (включая дополнительные окна) |
| **Home** (UV Editor) | Показать всю развёртку |
| **Space** | Развернуть или свернуть активное окно |
| **Ctrl+1**, **Shift+1**, **Shift+I** | Изолировать выделенное (повтор возвращает всё) |

### Marking menus и режимы компонентов

| Клавиша | Действие |
| --- | --- |
| **ПКМ** | Marking menu компонентов и объекта (`Vertex`, `Edge`, `Face`, `UV ▸`, `Object Mode`…; обычное меню Blender — пункт `Blender Context Menu`) |
| **Shift + ПКМ** | Marking menu инструментов по выделению (`Extrude`, `Bevel`, `Merge`, `Mapping`, `UV Groups ▸`…) |
| **Ctrl + ПКМ** | Marking menu конвертации выделения (`To Edges ▸`, `To Faces ▸`, `Grow`, `Shrink`, `Select Between`…) |
| **F8** | Объект ⇄ Компоненты (Edit Mode) |
| **F9 / F10 / F11 / F12** | Vertex / Edge / Face / UV |
| **Alt+F9** / **Alt+F12** / **F7** | Vertex Face / UV Shell / Multi |
| **Ctrl+F9 … Ctrl+F12** | Конвертировать выделение в вершины / рёбра / грани / UV |

### Выделение

| Клавиша | Действие |
| --- | --- |
| **Shift / Ctrl / Ctrl+Shift + клик** | Переключить (toggle) / убрать / добавить — единообразно в 3D и UV Editor (как в Maya) |
| **Рамка / лассо** (3D) | Выделяет насквозь без X-Ray; грани и рёбра берутся по касанию (`Shift / Ctrl / Ctrl+Shift` — toggle / remove / add) |
| **Tab + протяжка ЛКМ** | Кисть выделения (Maya Drag select): `Shift` — переключить, `Ctrl` — убрать, `Ctrl+Shift` — добавить. Короткий `Tab` — Edit Mode |
| **Двойной клик** по ребру / вершине | Выделить петлю (`Shift` — переключить петлю) |
| **Двойной клик** по грани | Выделить весь связный кусок под курсором |
| **Shift + двойной клик** по грани | Выделить кратчайшую цепочку граней от первой выделенной до последней |
| **Shift + .** (`>`) / **Shift + ,** (`<`) | Расширить / сузить выделение (`Ctrl+Shift + . / ,` — вдоль петли) |
| **Alt+D** / **Ctrl+Shift+I** | Снять выделение / инвертировать выделение |
| **B** | Soft Selection (Proportional Editing) вкл/выкл |
| **Q** / **W** | Инструмент выделения / Move (стрелки на выделении или на пивоте D) |

### Отображение, привязки и пивот

| Клавиша | Действие |
| --- | --- |
| **1 / 2 / 3** | Без сглаживания / Сглаживание с каркасом / Сглаживание Smooth Preview (Subdivision, уровень 2, только вьюпорт) |
| **4 / 5 / 6 / 7** | Каркас / Затенение / С текстурами / Свет (Material Preview) |
| **− / =** | Уменьшить / увеличить размер манипулятора (работает и с `Emulate Numpad`) |
| **X / C / V** (удерживать) | Временная привязка к сетке / к рёбрам (кривым) / к вершинам (в UV Editor `X`/`V` привязывают к сетке/UV-точкам, не трогая 3D-вид) |
| **D** (3D Object Mode) | Удерживать + клик — поставить origin на компонент; тянуть стрелки — двигать origin; при отпускании возвращается прежний инструмент |
| **D** (3D Edit Mode) | Удерживать + клик — пивот и origin на компонент (`Shift` — позиция, `Ctrl` — ориентация); короткое нажатие — сброс на выделение |
| **D + ПКМ** | Меню пивота: Center Pivot, Reset, Pin, Bake |
| **D** (UV Editor) | Удерживать + тянуть ЛКМ: переместить Anchor Point и Origin |

### Правка, скрытие и UV Editor

| Клавиша | Действие |
| --- | --- |
| **Z** / **Shift+Z** | Отменить (`Cmd+Z` тоже) / Повторить — каждое действие является отдельным шагом Undo |
| **Ctrl+D** / **Cmd+D** | Дублировать на месте |
| **Ctrl+G** / **Cmd+G** | Сгруппировать в пустой объект-группу в начале координат (сохраняет вложенную иерархию родитель–потомок) |
| **P** / **Shift+P** | Привязать (Parent) / Отвязать (Unparent с сохранением положения) |
| **Delete** / **Backspace** | Удалить (вершины и рёбра растворяются, грани и объекты удаляются); **Ctrl+Delete** — растворить рёбра и проходные вершины |
| **Ctrl+E** / **Ctrl+B** | Экструд (`E` тоже экструд) / Фаска (Bevel) |
| **Ctrl+Shift+X** | **Multi-Cut** в 3D Edit Mode / **Create UV Shell** в UV Editor |
| **Ctrl+Shift+Q** | Quad Draw (Poly Build) в Edit Mode |
| **Ctrl+L** (UV Editor) | Layout |
| **H** / **Ctrl+H**, **Alt+H**, **Shift+H** | Скрыть выделенное / Скрыть невыделенное / Показать скрытое (`Ctrl+Alt+H` — показать всё в Edit Mode) |
| **Ctrl+A** / **Alt+V** | Свойства активного объекта в Properties / Воспроизвести анимацию |

<details>
<summary>Что из Maya не перенесено и какие стандартные клавиши Blender заменены</summary>

#### Не перенесено из Maya

| Maya | Причина |
| --- | --- |
| `E` (вращение) и `R` (масштаб) | Оставлены из Blender: `E` — экструд, `R` — вращение |
| `S` (ключ анимации), `Shift+W/E/R` | `S` оставлен как масштаб; ключи ставятся через `I`, как в Blender |
| `G` (повторить последнее) | `G` оставлен как перемещение; повтор в Blender — `Shift+R` |
| `A` (показать всё) | `A` оставлен как «выделить всё»; показать всё — `Home` или `Shift+A` |
| `Space` (удержание — hotbox) | Hotbox не перенесён; короткое нажатие разворачивает окно |
| `T`, `Y`, `J`, `[ ]`, `Alt+Z/Y`, Hypershade / Node Editor | В Blender нет прямых аналогов |

#### Заменённые стандартные клавиши Blender

- `Z` (меню шейдинга) → режимы `4–7`;
- `X` (меню удаления) → `Delete`;
- `Shift+A` (Add) → `Shift+ПКМ` без выделения (создание примитивов);
- `Alt+ЛКМ` (петля) → двойной клик;
- `1/2/3` (режимы выделения) → `F9/F10/F11`;
- `Q` (Quick Favorites), `W` (выбор инструмента выделения), `D` (аннотации), `B` (рамка → `Q`), `Space` (воспроизведение → `Alt+V`), `Ctrl+A` (Apply → `ПКМ → Actions → Freeze Transformations`), `Ctrl+G` (коллекции → Group), `P`, `H/Alt+H/Shift+H`.

</details>

---

## Настройки и иконки

| Параметр | Где найти | Описание |
| --- | --- | --- |
| **Keyboard Profile** | `N → Mesh Workbench` / `UV Workbench → Workbench Options` | **Maya Hybrid** или **UV Workbench Only** (хранится в сцене) |
| **Right-click Marking Menus** | там же | Вкл/выкл marking menus на ПКМ / Shift+ПКМ / Ctrl+ПКМ |
| **Workbench Shelf** | там же | Вкл/выкл верхнюю полку инструментов в 3D View |
| **UV Workbench Mouse** | `UV Workbench → Workbench Options` | Режимы выделения, ограничения и модификаторы кликов в UV Editor как в Maya |
| **Icon Set** | `Preferences → Add-ons → UV Workbench` или `Workbench Options` | **Workbench** (встроенные 129 иконок) или **Maya (local)** |

### Иконки Workbench и опциональные иконки Maya

Аддон поставляется со встроенным набором из **129 иконок** (`uv_workbench/icons/workbench`), созданных генератором `tools/make_workbench_icons.py` (обзорный лист — `tools/icon_sheet.png`).

Если у вас установлена лицензионная Autodesk Maya, можно подключить её оригинальные иконки UV Toolkit: выгрузите их через `resourceManager -saveAs`, положите PNG в `uv_workbench/icons/maya` установленного аддона и переключите **Icon Set → Maya (local)** (недостающие иконки автоматически подхватятся из набора Workbench). Оригинальные иконки Autodesk в репозиторий и релизные архивы не входят.

---

## Что нового в 1.14.1

- **Единые модификаторы выделения Maya в UV Editor:** `Shift` — переключение (toggle), `Ctrl` — снятие, `Ctrl+Shift` — добавление, полностью синхронно с 3D-видом и кистью `Tab`.
- **Корректный возврат инструмента после удержания `D` в Object Mode:** отпускание `D` теперь восстанавливает предыдущий активный инструмент (Rotate / Scale / Select) и состояние гизмо.
- **Разделение Soft Selection `Volume` (3D) и `Global` (2D UV):** режимы спада теперь используют разные метрики расстояния.
- **Надёжные операции с объектами:** `Reset Transformations` в `ПКМ → Actions` очищает Location, Rotation и Scale; группировка `Ctrl+G` сохраняет вложенную иерархию родитель–потомок; многооконный режим поддерживается при перерисовке и `Shift+F`/`Shift+A`.
- **Мгновенная прогрузка иконок Mesh Workbench:** исправлена задержка загрузки иконок в боковой панели 3D-вида.
- Добавлен регрессионный набор тестов `tests/test_audit_fixes.py` (всего **23** фоновых и **14** GUI-тестов).

---

## Тесты

<details>
<summary>Фоновые автотесты (23 модуля, Blender --background)</summary>

```bash
for t in tests/test_*.py; do
  Blender --background --factory-startup --python-exit-code 1 --python "$t"
done
```

Список модулей:
- `tests/test_all_actions.py` — все действия UV Toolkit и меню
- `tests/test_anchor_origin.py` — Anchor Point и Origin
- `tests/test_audit_fixes.py` — регрессии Maya/RizomUV и исправления v1.14.1
- `tests/test_cut_loops.py` / `tests/test_cut_path.py` — Multi-Cut (петли и разрезы по поверхности)
- `tests/test_mapping.py` / `tests/test_projection_parity.py` / `tests/test_review_fixes_mapping.py` — проекции Maya и сверка с Maya (если установлена)
- `tests/test_marking_menus.py` — marking menus
- `tests/test_maya_extras.py` — Edit Edge Flow, Merge Edge, Reorder/Transfer Vertex Order, Booleans, Curves
- `tests/test_maya_hotkeys.py` / `tests/test_maya_select_pivot.py` — хоткеи, выделение насквозь, пивот D
- `tests/test_merge_shells.py` / `tests/test_merge_shells_impl.py` / `tests/test_merge_shells_real.py` — Merge Shells
- `tests/test_performance.py` — производительность на плотных мешах
- `tests/test_same_geometry.py` — Select Same Geometry
- `tests/test_shelf.py` / `tests/test_review_fixes_shelf.py` — верхняя полка Workbench
- `tests/test_uv_from_viewport.py` / `tests/test_uv_shells.py` — операции с UV-шеллами
- `tests/test_uv_groups.py` — UV-группы, Rectify, Straighten+Unfold, Similar Shells, Flat Region
- `tests/test_uv_qa.py` — UV QA (Overlaps, Outside Tile / UDIM, Texel Density)

</details>

<details>
<summary>Интерактивные GUI-тесты (14 скриптов, --enable-event-simulate)</summary>

```bash
Blender --factory-startup --enable-event-simulate --python tests/gui_marking_menus.py -- OUTPUT_DIR
Blender --factory-startup --enable-event-simulate --python tests/gui_anchor_selection.py -- OUTPUT_DIR
Blender --enable-event-simulate --python tests/gui_maya_keys.py -- OUTPUT_DIR
Blender --factory-startup --enable-event-simulate --python tests/gui_hotkey_regressions.py
Blender --factory-startup --enable-event-simulate --python tests/gui_compact_menu.py
Blender --factory-startup --enable-event-simulate --python tests/gui_cascade_reach.py
Blender --factory-startup --enable-event-simulate --python tests/gui_mapping_reach.py
Blender --factory-startup --enable-event-simulate --python tests/gui_hold_uv_point.py
Blender --factory-startup --enable-event-simulate --python tests/gui_paint_select.py
Blender --factory-startup --enable-event-simulate --python tests/gui_pick_piece.py
Blender --factory-startup --enable-event-simulate --python tests/gui_pivot_and_modes.py
Blender --factory-startup --enable-event-simulate --python tests/gui_maya_select_pivot.py
Blender --factory-startup --enable-event-simulate --python tests/gui_uv_groups.py -- OUTPUT_DIR
Blender --factory-startup --enable-event-simulate --python tests/gui_multi_cut.py
```

</details>

---

## Ограничения и документация

- **Изоляция UV в Edit Mode** работает через скрытие граней меша (скрытые грани пропадают и в 3D-виде до повторного вызова команды).
- **Smooth Preview (`2` / `3`)** действует только во вьюпорте (если в старой сцене из 1.5.4 остался модификатор `Maya Smooth Preview`, проверьте его флажок рендера).
- **Unfold, Optimize и Layout** выполняются движком Blender — финальные координаты могут отличаться от Maya, раскладка Automatic похожа на Maya, но не побитово идентична.
- **Transfer Vertex Order** требует идентичной топологии и направления нормалей у обоих мешей; при несовпадении команда безопасно отказывается.
- **Booleans Slice / Hole Punch / Cut Out** требуют меш без shape keys, без активных модификаторов и с single-user данными.
- **Map UV Border** пропускает шеллы без одной замкнутой границы из 4+ UV и выводит предупреждение.
- Не перенесены пункты отображения без аналога в Blender: `Toggle Border Edges`, `Toggle Hidden Triangles`, `Toggle Vertices`, `Toggle Shell Borders`, `Toggle Texture Borders`, примитивы `Spherical Harmonics` и `Ultra Shape`.

**Дополнительная документация:**
- [HOTKEYS.md](HOTKEYS.md) — полная шпаргалка по горячим клавишам и кисти выделения `Tab`.
- [docs/REFERENCE.md](docs/REFERENCE.md) — подробный справочник по всем командам и отличиям от Maya.
