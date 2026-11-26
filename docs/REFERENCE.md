# UV Workbench — подробный справочник

Аддон переносит рабочие операции из панели UV Toolkit в Maya 2026 в боковую панель Blender. В Blender откройте **UV Editing**. Вкладка **UV Workbench** открывается автоматически при входе в UV Editor. Для редактирования UV выберите меш и перейдите в **Edit Mode**. При выключенном UV Sync редактор показывает грани, выделенные в 3D-виде.

Для ручной установки ZIP откройте **Edit → Preferences → Add-ons → Install from Disk**, выберите архив и включите **UV Workbench**.

## Горячие клавиши Maya

Аддон ставит стандартные клавиши Maya 2026, оставляя Blender G/R/S, E, A и L. Полный справочник — [HOTKEYS.md](../HOTKEYS.md). Выключаются флажком **Maya Hotkeys** в боковой панели.

## Фокусировка и изоляция

| Клавиша | Действие |
| --- | --- |
| **F** | Показать выделенное в текущем 3D-виде или UV Editor |
| **Shift+F** | Показать выделенное во всех 3D-видах текущей рабочей области |
| **Shift+A** | Показать всю видимую сцену во всех 3D-видах текущей рабочей области. В UV Editor показать всё — **Home** |
| **Control+1** или **Shift+1** | Изолировать выделенное. Повторное нажатие восстанавливает предыдущую видимость. Shift+1 заменяет стандартное «добавить режим вершин» Blender в Edit Mode и Shift+1 для коллекций в Object Mode. При включённом Emulate Numpad клавиши также работают с Numpad 1; после переключения этой настройки нажмите F3 → Reload Scripts |

В Object Mode изоляция использует Local View текущего 3D-вида. В Edit Mode изоляция компонентов использует видимость редактируемого меша, общую для связанных 3D- и UV-редакторов. В UV Editor остаются видны грани, относящиеся к выделенным UV-компонентам.

**A** выделяет всё, как в Blender. Показать всё — **Home** или **Shift+A** (во всех видах). Полный список клавиш Maya — в [HOTKEYS.md](../HOTKEYS.md). Переключатель **Maya Hotkeys** находится в **Mesh Workbench** и **UV Workbench → Workbench Options**.

[Клавиши фокусировки Maya](https://help.autodesk.com/cloudhelp/2025/ENU/Maya-KeyboardShortcuts/files/GUID-F5379746-7A11-48C0-AFBA-D4B333D3B63A.htm) · [Isolate Select в Maya](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Basics/files/GUID-C885C0EA-A412-4528-B387-11BF093A45CC.htm)

## Anchor Point и Origin

В ПКМ-меню UV Editor под списком Maya есть два радиальных подменю.

- **Anchor Point ▸** выбирает точку рамки выделения, вокруг которой вращают и масштабируют. Направление жеста задаёт точку: вверх — Top, вниз-влево — Bottom Left. В списке есть Center и Reset Anchor.
- **Origin ▸** задаёт опорную точку и ставит выделение относительно неё:
  - вверх — Origin в точку, где нажата ПКМ;
  - влево — Origin в текущий Anchor;
  - вправо — **Move to Origin ▸**: жестом выбирается угол выделения, который встанет на Origin;
  - вниз — вращать и масштабировать вокруг Origin;
  - вправо-вверх — к 2D-курсору, влево-вниз — к 0,0, вправо-вниз — к центру тайла.

Origin показывается в UV Editor жёлтым крестиком. Его координаты и кнопки From Anchor, From Cursor, Anchor → Origin, Pivot at Origin есть в панели **Transform**.

Пример: выделите шелл A, выберите **Origin → Origin to Anchor** при Anchor Bottom Left. Затем выделите шелл B и выберите **Origin → Move to Origin → Bottom Left**. Нижний левый угол B встанет точно в нижний левый угол A.

## Marking menus как в Maya

С версии 1.4 marking menus рисует и обрабатывает сам аддон, а не pie-меню Blender. Содержимое и позиции перенесены 1:1 из MEL-скриптов Maya 2026 (`dagMenuProc.mel`, `contextPolyTools*MM.mel`, `polyConvertMM.mel`, `texturePanelMenus.mel`, `texturePanelCreatePopupContextMenu.mel`).

Поведение как в Maya:

- Зажмите кнопку, потяните к пункту и отпустите. Быстрый рывок без остановки тоже работает.
- До 8 радиальных пунктов, под ними линейный список (overflow). Если внизу нет места, список встаёт сбоку.
- Пункт с радиальным подменю раскрывает его под курсором, поэтому жесты цепляются: **ПКМ → вправо (UV) → вниз** = UV Shell.
- Пункты списка с ▸ раскрываются при наведении. □ справа открывает параметры команды.
- Если кликнуть и отпустить, не двигая мышь, меню остаётся открытым и пункт выбирается кликом.
- Возврат курсора в центр родительского меню закрывает подменю. Esc закрывает меню.
- Каждый пункт — один шаг Ctrl+Z.

| Сочетание | 3D Viewport | UV Editor |
| --- | --- | --- |
| **ПКМ** по мешу | N Edge, W Vertex, S Face, E UV ▸ (E UV, S UV Shell), SW Vertex Face, SE Multi, NE Object Mode, NW Navigate Graph ▸. Список: Select, Select All, Deselect All, Select Hierarchy, Invert Selection, Select Similar □, Make Live, DG Traversal / Inputs / Outputs / Paint / Metadata / Actions / UV Sets / Color Sets / Time Editor ▸, Scene Assembly ▸, Material Attributes, Assign New / Existing Material | S Face, N Edge, E UV, W Vertex, NW UV Shell. Список: Create, Select, Cut/Sew, Modify, Tools, View, Image, UV Sets |
| **ПКМ** по пустому месту | S Select All, N Complete Tool | — |
| **Shift+ПКМ** | Зависит от выделения, как `contextPolyToolsMM`: Object, Vertex, Edge, Face, UV, UV Shell или создание примитивов, если ничего не выделено | Зависит от режима компонентов: UV, UV Shell, Vertex, Edge, Face. Плюс Tools, Pinning, Constraints, Checker, Distortion |
| **Ctrl+ПКМ** | Конвертация `polyConvertMM`: To Edges / Faces / Vertices / UVs ▸, Grow / Shrink ▸, Edge Loop / Ring Utilities ▸, To Shell, To UV Shell, Selection Boundary | To Faces / Edges / UVs / Vertices ▸ (Perimeter, Contained, Loop, Ring), Grow / Shrink ▸, To UV Shell, To UV Shell Border |
| **Alt+ПКМ** | Приближение камеры, как в Maya. Контекстное меню Blender — пункт «Blender Context Menu» в ПКМ-меню | То же |

Переключатель **Right-click Marking Menus** доступен в обеих боковых панелях.

**ПКМ → UV → UV Shell** в 3D-виде включает UV Sync и выделяет острова текущих компонентов. Если компоненты не выделены, используется грань под точкой нажатия. Дальше ЛКМ заменяет выделение, Shift+ЛКМ переключает остров, Ctrl+ЛКМ убирает, Ctrl+Shift+ЛКМ добавляет.

В 3D Viewport откройте **N → Mesh Workbench**. Все 13 кнопок со второго снимка имеют собственные иконки. В Edit Mode доступны операции над компонентами.

| Секция | Кнопки |
| --- | --- |
| Mesh | Combine, Separate, Smooth, Boolean |
| Components | Extrude, Bevel, Smart Extrude, Add Divisions, Bridge |
| Tools | Multi-Cut, Target Weld, Connect, Quad Draw |

Vertex Face включает выбор отдельных углов граней в UV Editor. Smart Extrude использует Extrude Manifold, Multi-Cut использует Knife, Quad Draw использует Poly Build. В Select Clips, Scene Assembly и Make Live используются модели данных Blender. Snap to Faces включает привязку к видимым поверхностям. UV Workbench использует стандартное рисование и обработку жестов Blender.

[Документация Autodesk о Marking Menus](https://help.autodesk.com/cloudhelp/2024/ENU/Maya-Basics/files/GUID-8BA1A3AA-4C44-4779-8B22-0AAE3627E8EB.htm) · [Marking Menus в UV Editor](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Modeling/files/GUID-D60FE3EC-401D-4E83-B309-D53D9ED9BD14.htm)

## Сверка с панелью Maya

| Секция Maya | Команды и настройки в Blender |
| --- | --- |
| Selection | Vertex, Edge, Face, UV, Shell. Pick/Marquee, Drag и Tweak/Marquee. All, Clear, Inverse, Grow, Shrink, Grow/Shrink Along Loop. Условия по ориентации, границам геометрии и UV, edge loop/ring и shell. Object/World X/Y/Z, Topology и дополнительные оси UV U/V. |
| Pinning | Pin, Pin Tool, Invert Pinning, Unpin, Unpin All. Shift во время рисования Pin Tool снимает закрепление. Закреплённые UV удерживаются при преобразованиях Workbench и развёртке. |
| Select By Type | Back-Facing, Front-Facing, Overlapping, Non-Overlapping, Texture Borders, Unmapped. В существующей карте Blender нулевая UV-площадь служит признаком неразмеченной грани. |
| Soft Selection | Volume, Surface, Global и Object. Радиус в UV-пространстве, готовые профили, редактируемая кривая и Reset Curve. Для Surface расстояние считается по UV-рёбрам. В Volume и Global веса рассчитываются внутри каждого меша. |
| Transform | Девять положений pivot в выделении или указанной области, ручной ввод, Reset. U/V Position, восемь направлений Nudge, относительное и абсолютное перемещение, Step Snap, Retain Component Spacing, Distribute. Вращение CW/CCW, Scale U/V, Prevent Negative Scale, Flip U/V, Texel Density Get/Set и Map Size. Пресеты хранятся со сценой. |
| Transform → Tools | Grab, Lattice, Pinch, Smear, Symmetrize. Размер кисти и сетки задаётся в Workbench Options. |
| Create | Automatic, Normal-Based, Cylindrical, Planar, Spherical, Best Plane, Camera-Based, Contour Stretch. Best Plane рассчитывает плоскость из выбранных точек. Camera-Based использует открытый 3D View или камеру сцены. |
| Cut and Sew | Auto-Seams, Cut, Cut Tool, Create UV Shell, Create Shell (Grid), Sew, Sew Tool, Stitch Together, A to B / B to A. Auto-Seams ищет рёбра по углу между гранями. |
| Unfold | Optimize, Optimize Tool, Unfold, Unfold Tool, Unfold Along U/V, Straighten UVs с угловым допуском, Straighten Shell. |
| Align and Snap | Шесть направлений Align, Linear Align, девять положений Snap, Snap Together AB/BA, Snap and Stack, Match Grid, Match UVs, Normalize U/V. Для Snap Together выберите по одному опорному UV на двух шеллах. |
| Arrange and Layout | Distribute в четырёх направлениях с зазором, Target, Orient Shells, Orient to Edges, Stack Shells, Unstack Shells, Stack and Orient, Stack Similar, Gather, Randomize, Measure, Layout в 0–1 или UDIM, Layout Along U/V. |
| UV Sets | Создание пустой карты, переключение, дублирование, копирование и вставка, порядок, удаление, Propagate, Select Instances, Link Material, Auto-load Texture, UV Snapshot. Blender хранит карты в данных меша, поэтому связанные экземпляры уже используют одну карту. Для Paste требуется одинаковый порядок вершин и углов граней. |
| Display | Изображение, Checker, каналы, сетка, заливка и прозрачность UV, отображение искажения, Isolate Selection и UV Snapshot. |

## Клавиши

| Действие | Управление |
| --- | --- |
| Vertex / Edge / Face / UV / Shell | F9 / F10 / F11 / F12 / Alt+F12 в UV Editor |
| Конвертировать выделение / выделить периметр при конвертации | Ctrl / Ctrl+Shift при выборе режима |
| Добавить / убрать компоненты | Shift+ЛКМ / Ctrl+ЛКМ |
| Tweak/Marquee | Выберите Move, Rotate или Scale и перетащите компонент средней кнопкой мыши |
| Параметры операции | Shift+клик на кнопках с соответствующей подсказкой |
| Кисти и Lattice | ЛКМ в UV Editor, Enter применяет, Esc отменяет сеанс инструмента |

## Иконки

Кнопки UV Toolkit используют оригинальные иконки Maya. Они выгружены из локальной Maya 2026 командой `resourceManager -saveAs` в `uv_workbench/icons/maya`. Это графика Autodesk для личного использования с лицензией Maya, поэтому не распространяйте эту папку. Без неё аддон работает и показывает текстовые подписи.

## Тесты

```
Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_shells.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_all_actions.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_marking_menus.py
Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_hotkeys.py
```

Клавиши в живом окне с вашими настройками: `Blender --enable-event-simulate --python tests/gui_maya_keys.py -- OUTPUT_DIR`.

Проверка в живом интерфейсе: `Blender --factory-startup --enable-event-simulate --python tests/gui_marking_menus.py -- OUTPUT_DIR`. Скрипт открывает отдельное окно Blender, имитирует ПКМ, Shift+ПКМ и Ctrl+ПКМ, сохраняет отрисовку меню в PNG и закрывает окно. 

## Отличия расчётов

Automatic, Optimize, Unfold и Layout используют алгоритмы Blender и могут дать другие координаты и раскладку, чем Maya. Auto-Seams, кисти, Straighten Shell, Stack Similar и Topology Symmetry используют собственные реализации Workbench. Topology Symmetry лучше всего работает с симметричной связностью и ребром на плоскости симметрии. В Blender UV разных углов различаются позициями. Cut записывает шов и использует субпиксельный сдвиг там, где новые границы иначе совпали бы.

[Описание UV Toolkit от Autodesk](https://help.autodesk.com/cloudhelp/2024/ENU/Maya-Modeling/files/GUID-73BF7546-3BF2-44F3-9192-15A024CEC173.htm) · [API UV-операторов Blender](https://docs.blender.org/api/main/bpy.ops.uv.html)
