# UV Workbench — UV Toolkit, marking menus и горячие клавиши Maya в Blender

Аддон для **Blender 5.3**, который переносит в Blender привычную работу из Maya 2026:

- **UV Toolkit** — боковая панель UV Editor с командами Maya: выделение, пиннинг, проекции, Cut/Sew, Unfold/Optimize, выравнивание, Stack/Orient, texel density и другие;
- **Верхняя полка** включает **Select Same Geometry** для выделения повторяющихся объектов и связных деталей внутри объединённого меша.
- **marking menus** — радиальные меню на ПКМ, Shift+ПКМ и Ctrl+ПКМ с тем же содержимым и жестами, что в Maya;
- **горячие клавиши Maya** — навигация Alt+мышь, F / Shift+F, изоляция, F8–F12, 1–7, привязки X/C/V, Z/Shift+Z и т. д. Клавиши Blender **G / R / S, E, A** оставлены как в Blender, **L** выделяет весь связный кусок под курсором (не останавливаясь на швах);
- **Anchor Point и Origin** — точная расстановка UV-шеллов относительно друг друга и выбранной точки.

![Marking menu в 3D: ПКМ по объекту и подменю UV Sets](docs/images/3d-rmb-cascade.png)

> Аддон не связан с Autodesk. Названия пунктов повторяют меню Maya, чтобы руки работали по памяти; часть расчётов (Unfold, Optimize, Layout и др.) выполняется алгоритмами Blender.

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
4. Профиль клавиш выбирается в **Keyboard Profile** (N → Mesh Workbench или UV Workbench → Workbench Options). **Maya Hybrid** сохраняет текущую раскладку, **UV Workbench Only** возвращает клавиатуру Blender. Marking menus и UV-мышь управляются своими переключателями.

## Что работает

### Верхняя полка Workbench

Под строкой **File / Edit / …** полка показывается в верхней панели инструментов 3D View (окно модели, в UV Editor её нет). Кнопки идут со своими иконками Workbench (Hist, NH, Inve, RT, FT, BP с подписями); локальные иконки Maya из `icons/maya`, если они положены, заменяют их. В узкой области она сворачивается в меню **Shelf**. Переключатель **Workbench Shelf** находится в **N → Mesh Workbench** и **N → UV Workbench → Workbench Options**. Для отображения панели в редакторе включите **Show Tool Settings**.

Кнопки идут в порядке полки Maya P62 Assets. **Delete History** запекает результат модификаторов выделенных мешей (в Edit Mode — мешей в режиме редактирования) с подтверждением; модификаторы, скрытые во вьюпорте, тоже запекаются с их viewport-настройками. **Non-Deformer History** для выделенных мешей применяет поддерживаемые modeling-модификаторы от начала стека до первого деформера или неподдерживаемого модификатора. **Invert Selection** учитывает активный редактор. **Reset** и **Freeze** сбрасывают и применяют трансформации. **Center Pivot** на полке ставит origin и манипулятор в центр габаритов объекта, даже если в Edit Mode выделена только часть меша. Reset работает с любыми объектами (включая Empty); Freeze и Center Pivot обрабатывают поддерживаемые типы и сообщают, какие объекты пропущены.

**Merge Shells** (рядом с Select Same Geometry, а также Shift+ПКМ → Merge Shells) превращает куски одного меша — стены, балки, рамы, заходящие друг в друга или стыкующиеся гранями, — в одну чистую оболочку: удаляет части граней внутри других кусков, грани в местах стыка спина к спине и точные дубли, режет оставшиеся грани по линиям пересечения и сваривает совпадающие вершины. Касанием считается зазор до 0,5 мм в мировых единицах (масштаб объекта учитывается, поэтому модели из FBX с масштабом 0,01 и большими координатами тоже сливаются); удаляются только грани, которые смотрят друг на друга. Декали, двусторонние карточки и тонкие детали, просто лежащие на стене, не трогаются. Если выделено несколько мешей, они сначала объединяются в активный, как Combine. Работает в Object Mode и в Edit Mode (обрабатывается весь меш), сохраняет UV, материалы, сглаживание, швы и острые рёбра. Модификаторы не применяются. Меш с shape keys кнопка не трогает, а если сливать нечего — сообщает об этом и ничего не меняет.

**Select Same Geometry** рядом с **Invert Selection** выделяет видимые копии по образцу. В Object Mode выделите один меш. В Edit Mode выделите вершину, ребро или грань детали, и поиск охватит связные детали в редактируемых мешах. Кнопка заменяет выделение найденными совпадениями и показывает их число. Совпадение определяется по форме, размеру и топологии исходного меша, в том числе у повёрнутых и перемещённых копий с другими именами или порядком вершин. Материалы, UV и результат модификаторов при сравнении игнорируются.

**Bake Pivot** использует позицию и ориентацию 3D Cursor, сохраняя мировые координаты геометрии и дочерних объектов. Неподходящие объекты пропускаются с сообщением. **Set to Face** задаёт нормали выделенным углам. **Contiguous Edges** расширяет выделение от выбранных рёбер, а **To Edge Perimeter** выбирает граничные рёбра. Обе команды работают в Blender и выбирают те же рёбра, что Maya.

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

### Multi-Cut как в Maya

**Multi-Cut** (Shift+ПКМ → W, кнопка в Mesh Workbench или Ctrl+Shift+X) работает как одноимённый инструмент Maya 2026:

| Действие | Что делает |
| --- | --- |
| ЛКМ по вершине, ребру или грани | Поставить точку разреза; клик по первой точке замыкает разрез |
| Shift+ЛКМ | Точка на ребре с шагом **Cut Snap %** (по умолчанию 25 %, середина ребра попадает в шаг) |
| Ctrl+ЛКМ (на Mac также Cmd+ЛКМ) | Вставить петлю рёбер по всему кольцу там, где курсор на ребре |
| Ctrl+Shift+ЛКМ | Петля с шагом Cut Snap % |
| Ctrl+СКМ | Петля ровно по центру |
| Ctrl+колёсико (или Ctrl+Numpad +/−) | Число петель: несколько петель встают равномерно |
| Протяжка ЛКМ мимо меша | Slice — разрез плоскостью вдоль протянутой линии (по выделенным граням, без выделения — по всему мешу) |
| СКМ с протяжкой | Подвинуть последнюю точку |
| Backspace / Delete | Убрать последнюю точку |
| Enter / Space | Выполнить разрез; ПКМ — выполнить и выйти; Esc — сбросить точки, повторно — выйти |

Разрез между точками идёт по поверхности через все грани на пути, как в Maya. Петли идут по кольцу четырёхугольников и останавливаются на треугольниках, n-гонах и границах; UV, атрибуты, материалы и shape keys интерполируются. Переключатель **Edge Flow** в Mesh Workbench ставит новые петли на кривизну поверхности. Каждое действие — отдельный шаг отмены, навигация Alt+мышь работает, пока инструмент активен.

Команды Maya, для которых в Blender нет готового оператора, написаны в аддоне (`uv_workbench/mesh_extras.py`) и работают без Maya:

- **Edit Edge Flow** ставит выделенные петли на гладкую кривую между соседними петлями;
- **Merge Edge Tool** сливает два выделенных граничных ребра;
- **Reorder Vertices** нумерует вершины от трёх соседних вершин одной грани (выделяются по очереди, Shift-клик); **Transfer Vertex Order** переносит этот порядок с активного меша на второй меш с той же топологией (в обоих выделите одни и те же три вершины);
- **Booleans → Slice / Hole Punch / Cut Out**: активный меш режется остальными выделенными; остаётся открытый меш без граней резака, резаки прячутся, как в Maya;
- **Project Curve on Mesh** создаёт кривую на поверхности меша по центральной линии исходной (вдоль направления взгляда, иначе по ближайшей точке); **Split Mesh with Projected Curve** режет меш кривой;
- **Assign Invisible Faces** делает выделенные грани невидимыми вне Edit Mode и на рендере (атрибут `uvw_invisible` и модификатор Geometry Nodes «Invisible Faces»); повтор на тех же гранях возвращает их;
- **Apply Color** закрашивает выделенные вершины или грани в активном Color Attribute;
- **Smart Extrude**, **Duplicate Edges**, **Remesh**, **Retopologize** — через соответствующие инструменты Blender;
- Shift+ПКМ без выделения: **Pipe, Helix, Gear, Soccer Ball, Super Ellipse, Type, SVG** вдобавок к стандартным примитивам;
- UV: **Delete UVs** (грани собираются в точку 0,0 и находятся через Select Unmapped Faces), **Map UV Border** (граница шелла на края 0–1), **Display Image**; подменю **Mapping** в UV-меню 3D-вида — радиальное, как в Maya.

Не перенесены пункты, для которых в Blender нет отображения: Toggle Border Edges, Toggle Hidden Triangles и Toggle Vertices во вьюпорте, Toggle Shell Borders и Texture Borders в UV Editor, а также примитивы Spherical Harmonics и Ultra Shape.

Меню само подстраивается под размер окна: длинный список не перекрывает кольцо, при нехватке места делится на колонки, подменю открывается сбоку от родителя, горизонтальные промежутки кольца уменьшаются при нехватке ширины. Если меню приходится сдвинуть целиком, курсор переносится в его центр. Когда кольцо не помещается, команды доступны списком с прокруткой. Клик открывает подменю, **Back** возвращает к предыдущему списку. В узком UV Editor боковая панель открывается по N, чтобы сохранить место для холста.

### Выделение и пивот как в Maya (3D-вид)

**Рамка и лассо выделяют насквозь.** В Edit Mode рамка (инструмент Select Box, а также протяжка мимо манипулятора в Move / Rotate / Scale) и лассо берут все компоненты внутри фигуры, включая скрытые за поверхностью и обращённые от камеры — как marquee в Maya с выключенным Camera-based selection. Режим X-Ray для этого не нужен, вид не меняется.

- Грани берутся, как только рамка их **касается** (Maya: Select faces with → Whole face), рёбра тоже. Опция **Select Whole Faces** выключает это: тогда в рамку должен попасть центр грани.
- Клик по-прежнему выбирает ближайший к камере компонент.
- Модификаторы как в Maya: **Shift** — переключить, **Ctrl** — убрать, **Ctrl+Shift** — добавить. В Object Mode рамка работает с теми же модификаторами (объекты за другими объектами Blender и так берёт).
- **Camera-Based Selection** (ПКМ → Camera-Based Selection, либо N → Mesh Workbench → Selection and Pivot) возвращает выделение только видимого.
- Кисть **Tab** осталась camera-based — в Maya у Drag select своя настройка глубины, и по умолчанию она включена.

**Манипулятор стоит на выделении.** Пока пивот не задан вручную, манипулятор находится в центре габаритов выделенных компонентов (Bounding Box Center), как в Maya.

**D — Edit Pivot в любом режиме.** Удерживайте **D** и кликните по вершине, ребру или грани: пивот встанет на вершину, середину ребра или центр грани (под указателем виден жёлтый маркер).

| Режим | Что делает D + клик |
| --- | --- |
| **Object Mode** | Удержание D показывает стрелки Move. Клик ставит origin и манипулятор в точку, а перетаскивание стрелок двигает только origin (V / C / X включают привязки) |
| **Edit Mode** | Ставит пивот манипулятора **и** origin объекта одновременно. Оси манипулятора выравниваются по компоненту. **Shift**+клик — только позиция, **Ctrl**+клик — только ориентация |
| **UV Editor** | Тянуть ЛКМ: Anchor Point и Origin ставятся вместе |

- Пивот остаётся после отпускания D и **сбрасывается при смене выделения** — манипулятор возвращается к выделенным точкам (в Maya так же; **Pin Component Pivot** закрепляет пивот). Origin при этом остаётся там, куда поставлен.
- Короткое нажатие **D** без клика — манипулятор обратно на выделение. **Esc** при зажатой D отменяет установку.
- 3D Cursor Blender используется как носитель пивота только на это время: его положение, Pivot Point и Transform Orientation возвращаются после сброса.
- В Edit Mode Maya двигает только пивот инструмента, не трогая пивот объекта. Чтобы было так же, выключите **D Also Moves the Origin** (в меню пивота или N → Mesh Workbench).

**Меню пивота: ПКМ при зажатой D** (а также ПКМ → Pivot ▸). Направления как в marking menu Maya в режиме Edit Pivot:

| Жест | Команда |
| --- | --- |
| вправо | **Center Pivot** — origin и манипулятор в центр габаритов: выделенных компонентов в Edit Mode, всего объекта в Object Mode (Maya: `xform -cpc`) |
| вниз | **Reset Pivot** — манипулятор обратно на выделение |
| вниз-вправо / вниз-влево | Reset Pivot Position / Reset Pivot Orientation |
| вверх | Pin Component Pivot |
| вверх-вправо / вверх-влево | Snap Pivot Position / Snap Pivot Orientation (вкл/выкл) |
| влево | **Bake Pivot** — origin объекта в текущий пивот манипулятора |

**Center Pivot** есть и прямо в ПКМ-меню объекта и компонентов, в любом режиме.

### UV Editor

| ПКМ: компоненты и команды | Shift+ПКМ: инструменты |
| --- | --- |
| ![UV ПКМ](docs/images/uv-rmb.png) | ![UV Shift+ПКМ](docs/images/uv-shift-rmb-tools.png) |

Боковая панель **UV Workbench** повторяет UV Toolkit Maya: режимы Vertex / Edge / Face / UV / Shell, Pick/Marquee/Drag, выделение (Grow/Shrink, по петле, по типу), Pinning, Soft Selection, Transform (Pivot, Origin, Move/Rotate/Scale, Flip), Create (проекции), Cut and Sew, Unfold, Align and Snap, Arrange and Layout, Measure (texel density).

![Панель UV Workbench](docs/images/uv-panel.png)

### Mapping как в Maya

**Shift+ПКМ → Mapping** в 3D-виде открывает Planar Map X/Y/Z, Planar, Cylindrical, Spherical, Automatic, Camera-Based и Normal-Based. Проекции также доступны в **UV Workbench → Create**. Всё считается в Blender, Maya не нужна; UV записываются только выбранным граням текущей карты.

- **Planar Map X/Y/Z** и **Planar** проецируют вдоль мировых осей в системе Maya (Y — вверх) и растягивают выделение на квадрат 0–1; **Keep Image Ratio** сохраняет пропорции. Результат совпадает с Maya 2026.
- **Cylindrical** и **Spherical** — как Maya с Smart Fit: ось Y через центр габаритов выделения, U — угол вокруг оси, V — высота (цилиндр) или широта (сфера). Результат совпадает с Maya, кроме граней, которые охватывают саму ось (крышки), — их Maya режет произвольно.
- **Automatic** раскладывает грани по наборам плоскостей Maya (4, 5, 6, 8 или 12), каждый связный кусок становится шеллом, все шеллы в одном масштабе укладываются в квадрат 0–1 с отступом **Spacing**. Шеллы и масштаб как в Maya, сама раскладка в квадрате похожая, но не идентичная.
- **Best Plane** проецирует на плоскость, наилучшим образом проходящую через выделение, длинной стороной вдоль U.
- **Camera-Based** использует текущий 3D View, **Normal-Based** — среднюю нормаль выделения.

Shift-клик по кнопке открывает настройки команды: направление и Keep Image Ratio у Planar, число плоскостей и Spacing у Automatic.

### UV QA перед экспортом

В **Edit Mode** откройте **UV Editor → N → UV Workbench → UV QA** и нажмите **Scan UVs**. Проверяются активные UV-карты редактируемых мешей, включая невыделенные грани. Скрытые грани пропускаются.

- **Overlaps** находит пересечения с площадью, включая наложенные друг на друга острова. Общее ребро или вершина пересечением не считаются.
- **Outside Tile** отмечает острова, которые выходят из разрешённых тайлов или пересекают границу между ними. **Image UDIMs** берёт список тайлов из активного UDIM-изображения, для обычного изображения используется 1001. **Single Tile** позволяет задать тайл вручную.
- **Texel Density** сравнивает плотность каждого острова с целью в px/unit и допуском в процентах. Она рассчитывается по площади UV и поверхности в мировом масштабе при заданном размере карты. Вырожденные острова тоже отмечаются.

Кнопки **Select Overlaps**, **Select Outside Tile**, **Select Texel Density** и **Select All Issues** повторяют проверку на текущих UV и выделяют целые проблемные острова. При выключенном UV Sync в 3D дополнительно выделяются грани этих островов, чтобы они стали видны в UV Editor.

### Anchor Point и Origin

Чтобы поставить точку вручную, зажмите **D** в UV Editor и перетащите её ЛКМ. Отпустите D, чтобы применить, или нажмите Esc для отмены. В профиле **Maya Hybrid** по умолчанию D перемещает **Anchor Point и Origin вместе** (как единый пивот Maya). Пункт **N → UV Workbench → Transform → Hold D Edits** оставляет D только Anchor Point или только Origin.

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
| **L** | Выделить весь связный кусок под курсором (не останавливается на швах). Shift+L — снять выделение с куска, Ctrl+L — расширить выделение до целых кусков |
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

В профиле **Maya Hybrid** удерживайте **Tab** и ведите ЛКМ по модели или UV. **Shift** переключает выделение каждого затронутого элемента один раз за мазок, **Ctrl** снимает, **Ctrl+Shift** добавляет.

| Клавиша | Действие |
| --- | --- |
| Shift + клик | Добавить в UV Editor, переключить в 3D |
| **Рамка / лассо** (3D) | Выделяет насквозь: и скрытые за поверхностью компоненты, как marquee в Maya. Грани и рёбра — по касанию |
| **Shift / Ctrl / Ctrl+Shift + рамка** (3D) | Переключить / убрать / добавить (как в Maya) |
| **Двойной клик** по ребру или вершине | Выделить петлю. С Shift — переключить выделение петли |
| **Двойной клик** по грани | Выделить всю связанную деталь под курсором |
| **Shift + двойной клик** по последней грани | Выделить цепочку от первой выделенной грани до последней. Клик по другой детали добавляет её к выделению |
| **Ctrl + ПКМ → Select Between** | Заполнить кратчайший путь между двумя выделенными вершинами, рёбрами или гранями одного меша |
| **Shift + .** ( > ) | Расширить выделение |
| **Shift + ,** ( < ) | Сузить выделение |
| **Ctrl+Shift + .** / **Ctrl+Shift + ,** | Расширить / сузить вдоль петли |
| **Alt+D** | Снять выделение |
| **Ctrl+Shift+I** | Инвертировать выделение |
| **B** | Мягкое выделение (Proportional Editing) вкл/выкл |
| **Q** | Инструмент выделения |
| **W** | Move в 3D View: показывает стрелки на выделении или на пивоте, заданном через D |

### Отображение

| Клавиша | Действие |
| --- | --- |
| **1** | Без сглаживания |
| **2** | Сглаживание с каркасом |
| **3** | Сглаживание в 3D-виде (Subdivision, уровень 2) |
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
| **D** (3D View, Object Mode) | Удерживать + клик по вершине / ребру / грани — origin объекта туда. Тянуть манипулятор — двигать origin |
| **D** (3D View, Edit Mode) | Удерживать + клик — пивот манипулятора и origin на компонент (Shift — только позиция, Ctrl — только ориентация). Короткое нажатие — манипулятор снова на выделении |
| **D + ПКМ** | Меню пивота: Center Pivot, Reset, Pin, Bake |
| **D** (UV Editor) | Удерживать и тянуть ЛКМ: Anchor Point и Origin вместе. Transform → Hold D Edits оставляет что-то одно |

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
| **Ctrl+Delete** | Растворить рёбра и подходящие вершины (с двумя оставшимися рёбрами) |
| **Ctrl+E** | Экструд, как в Maya. **E** тоже экструд |
| **Ctrl+B** | Фаска (Bevel) |
| **Ctrl+Shift+X** | Multi-Cut как в Maya (точки, Ctrl+клик — петля, Ctrl+колёсико — несколько петель), в Edit Mode |
| **Ctrl+Shift+Q** | Quad Draw (Poly Build), в Edit Mode |
| **Ctrl+A** | Свойства активного объекта в открытом Properties |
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
| **Keyboard Profile** | N → Mesh Workbench / UV Workbench → Workbench Options | **Maya Hybrid** или **UV Workbench Only**. Выбор хранится в сцене |
| **Right-click Marking Menus** | там же | ПКМ / Shift+ПКМ / Ctrl+ПКМ открывают marking menus. Обычное контекстное меню Blender — пункт **Blender Context Menu** в ПКМ-меню |
| **UV Workbench Mouse** | UV Workbench → Workbench Options | Режимы выделения, ограничения и порядок кликов в UV Editor как в Maya |

## Иконки Maya (необязательно)

Аддон поставляется со своим набором иконок (`uv_workbench/icons/workbench`, 129 штук): они нарисованы с нуля генератором `tools/make_workbench_icons.py` (PySide6, можно запускать через mayapy), обзорный лист — `tools/icon_sheet.png`. Если у вас есть лицензионная Maya, можно поставить её оригинальные иконки UV Toolkit: выгрузите их командой `resourceManager -saveAs` и положите PNG в `uv_workbench/icons/maya` установленного аддона — затем выберите **Icon Set → Maya (local)** в настройках аддона (Edit → Preferences → Add-ons → UV Workbench) или в панели **Workbench Options**; недостающие файлы берутся из набора Workbench. Иконки Maya — графика Autodesk, поэтому в репозиторий они не входят.

## Тесты

Автотесты запускаются в фоне:

```
Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_shells.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_qa.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_mapping.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_extras.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_cut_loops.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_cut_path.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells_impl.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells_real.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_from_viewport.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_select_pivot.py
# Compares the projections with Autodesk Maya when it is installed; without Maya only checks Blender's results.
Blender --background --factory-startup --python-exit-code 1 --python tests/test_projection_parity.py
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
Blender --factory-startup --enable-event-simulate --python tests/gui_hotkey_regressions.py
Blender --factory-startup --enable-event-simulate --python tests/gui_compact_menu.py
Blender --factory-startup --enable-event-simulate --python tests/gui_hold_uv_point.py
Blender --factory-startup --enable-event-simulate --python tests/gui_pick_piece.py
Blender --factory-startup --enable-event-simulate --python tests/gui_pivot_and_modes.py
Blender --factory-startup --enable-event-simulate --python tests/gui_maya_select_pivot.py
Blender --factory-startup --enable-event-simulate --python tests/gui_multi_cut.py
```

## Ограничения

- Изоляция UV в Edit Mode использует скрытие граней меша. Скрытые грани пропадают также из 3D-вида до повторной команды.
- Предпросмотр, созданный клавишами 2/3 с версии 1.5.5, действует только в 3D-виде. Если в старом файле есть модификатор `Maya Smooth Preview` из 1.5.4, проверьте его флажок рендера в Properties. По одному имени нельзя надёжно отличить его от обычного модификатора.

- Unfold, Optimize и Layout считаются алгоритмами Blender — координаты могут отличаться от Maya. Раскладка шеллов у Automatic похожа на Maya, но не идентична.
- **Transfer Vertex Order** требует одинаковой топологии и одинакового направления граней (нормалей) у обоих мешей; иначе команда отказывается, а не портит порядок.
- **Booleans Slice/Hole Punch/Cut Out** не работают с мешем, у которого есть shape keys или включённые модификаторы, а также с мешем, общим для нескольких объектов, — сначала примените их или сделайте меш single user.
- **Map UV Border** пропускает шеллы без одной замкнутой границы из четырёх и более UV и сообщает об этом.
- Hotbox (удержание Space) не перенесён: короткое нажатие Space разворачивает окно.
- Клавиши Maya без аналогов в Blender (T, Y, J, [ ], клавиши Hypershade и Node Editor) не назначены.

Подробный справочник по всем командам и отличиям от Maya — [docs/REFERENCE.md](docs/REFERENCE.md).
