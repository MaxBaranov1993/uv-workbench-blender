"""Use the installed Autodesk engine for UV projection and edge selection."""

from dataclasses import dataclass
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import bmesh
import bpy
from mathutils import Matrix

from .topology import UVTopology, edit_objects, selection_mode


AXIS_ACTIONS = {f'PLANAR_{axis}': axis.lower() for axis in 'XYZ'}
NATIVE_ACTIONS = set(AXIS_ACTIONS) | {'PLANAR', 'BEST_PLANE', 'CYLINDER', 'SPHERE', 'AUTOMATIC'}
_TO_MAYA = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))


def find_mayapy():
    explicit = os.environ.get("UV_WORKBENCH_MAYAPY")
    if explicit:
        path = Path(explicit).expanduser()
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    executable = "mayapy.exe" if os.name == "nt" else "mayapy"
    candidates = []
    if location := os.environ.get("MAYA_LOCATION"):
        candidates.append(Path(location) / "bin" / executable)
    if found := shutil.which(executable):
        candidates.append(Path(found))
    for root, pattern in ((Path("/Applications/Autodesk"), "maya*/Maya.app/Contents/bin/mayapy"),
                          (Path("/usr/autodesk"), "maya*/bin/mayapy"),
                          (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Autodesk",
                           "Maya*/bin/mayapy.exe")):
        candidates.extend(sorted(root.glob(pattern), reverse=True))
    return next((str(p) for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


def engine_for(settings, action):
    if settings.mapping_engine == 'BLENDER':
        return None
    if action not in NATIVE_ACTIONS:
        if settings.mapping_engine == 'MAYA':
            raise ValueError("This command needs a Maya viewport. Choose Auto or Blender to use the local projection")
        return None
    executable = find_mayapy()
    if executable is None and settings.mapping_engine == 'MAYA':
        raise ValueError("Maya's mayapy executable was not found")
    return executable


def viewport_faces(context, bm):
    vert, edge, face = context.tool_settings.mesh_select_mode
    if face:
        return [f for f in bm.faces if not f.hide and f.select]
    if edge:
        return [f for f in bm.faces if not f.hide and any(e.select for e in f.edges)]
    return [f for f in bm.faces if not f.hide and any(v.select for v in f.verts)] if vert else []


@dataclass
class MeshTarget:
    obj: object
    payload: dict
    bm: object = None

    def write(self, coordinates):
        if self.bm is not None:
            layer = self.bm.loops.layers.uv.active or self.bm.loops.layers.uv.verify()
            self.bm.faces.ensure_lookup_table()
            for index, row in zip(self.payload["selected"], coordinates):
                for loop, uv in zip(self.bm.faces[index].loops, row):
                    loop[layer].uv = uv
            bmesh.update_edit_mesh(self.obj.data, loop_triangles=False, destructive=False)
        else:
            mesh = self.obj.data
            layer = mesh.uv_layers.active or mesh.uv_layers.new(name="UVMap")
            for index, row in zip(self.payload["selected"], coordinates):
                for corner, uv in zip(mesh.polygons[index].loop_indices, row):
                    layer.uv[corner].vector = uv
            mesh.update()


def targets(context):
    if context.mode == 'OBJECT':
        seen = set()
        selected = context.selected_editable_objects
        for obj in selected:
            if obj.type != 'MESH' or obj.data in seen or not obj.data.polygons:
                continue
            seen.add(obj.data)
            vertices = [v.co for v in obj.data.vertices]
            faces = [list(f.vertices) for f in obj.data.polygons]
            yield make_target(obj, vertices, faces, list(range(len(faces))))
        return

    uv_view = context.area and context.area.ui_type == 'UV'
    mode = selection_mode(context) if uv_view else None
    for obj in edit_objects(context):
        if uv_view:
            uv_mesh = UVTopology(context, obj)
            bm = uv_mesh.bm
            picked = uv_mesh.chosen_faces(mode) if uv_mesh.layer else viewport_faces(context, bm)
        else:
            bm = bmesh.from_edit_mesh(obj.data)
            picked = viewport_faces(context, bm)
        if not picked:
            continue
        bm.verts.index_update()
        bm.faces.index_update()
        indices = sorted(f.index for f in picked)
        vertices = [v.co for v in bm.verts]
        faces = [[v.index for v in f.verts] for f in bm.faces]
        yield make_target(obj, vertices, faces, indices, bm)


def make_target(obj, vertices, faces, selected, bm=None):
    transform = _TO_MAYA @ obj.matrix_world @ _TO_MAYA.transposed()
    matrix = [transform[row][column] for column in range(4) for row in range(4)]
    return MeshTarget(obj, {"vertices": [(x, z, -y) for x, y, z in vertices], "faces": faces,
                            "selected": selected, "matrix": matrix}, bm)


def diagnostic_tail(output):
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    return " | ".join(lines[-4:])[-1200:]


def run_engine(executable, request):
    worker = Path(__file__).with_name("maya_mapping_worker.py")
    with tempfile.TemporaryDirectory(prefix="uv-workbench-maya-") as folder:
        directory = Path(folder)
        source, result = directory / "request.json", directory / "result.json"
        source.write_text(json.dumps(request), encoding="utf-8")
        env = os.environ.copy()
        for key in ("PYTHONHOME", "PYTHONPATH", "MAYA_SCRIPT_PATH", "MAYA_MODULE_PATH"):
            env.pop(key, None)
        env.update(MAYA_APP_DIR=str(directory), MAYA_SKIP_USERSETUP_PY="1")
        try:
            process = subprocess.run([executable, str(worker), str(source), str(result)], env=env,
                                     capture_output=True, text=True, errors="replace", timeout=60)
            details = diagnostic_tail(process.stderr)
            if process.returncode or not result.is_file():
                reason = details or diagnostic_tail(process.stdout) or "no diagnostic output"
                raise ValueError(f"Maya mapping process exited {process.returncode}: {reason}")
            response = json.loads(result.read_text(encoding="utf-8"))
        except subprocess.TimeoutExpired as error:
            reason = diagnostic_tail(error.stderr) or diagnostic_tail(error.stdout)
            raise ValueError("Maya mapping timed out after 60 seconds" + (f": {reason}" if reason else "")) from error
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid Maya response: {error}" + (f" · {details}" if details else "")) from error
        except OSError as error:
            raise ValueError(f"Maya mapping process failed: {error}") from error
        if "error" in response:
            raise ValueError(f"Maya mapping failed: {response['error']}" + (f" · {details}" if details else ""))
        return response


def project(context, action, executable):
    settings = context.scene.uv_workbench
    meshes_to_project = list(targets(context))
    if not meshes_to_project:
        raise ValueError("Select faces or an editable mesh to project")
    axis = AXIS_ACTIONS.get(action, 'b' if action == 'BEST_PLANE' else settings.maya_planar_axis.lower())
    request = {
        "action": action, "axis": axis, "keep_ratio": settings.maya_keep_image_ratio,
        "planes": int(settings.maya_auto_planes), "spacing": settings.maya_auto_spacing,
        "meshes": [target.payload for target in meshes_to_project],
    }
    response = run_engine(executable, request)
    coordinates = response["coordinates"]
    if len(coordinates) != len(meshes_to_project):
        raise ValueError("Maya did not return all selected meshes")
    for target, rows in zip(meshes_to_project, coordinates):
        indices = target.payload["selected"]
        if len(rows) != len(indices) or any(
                len(row) != len(target.payload["faces"][index])
                or any(len(uv) != 2 or not all(isfinite(n) for n in uv) for uv in row)
                for index, row in zip(indices, rows)):
            raise ValueError("Maya returned incomplete or invalid face UVs")
    for target, rows in zip(meshes_to_project, coordinates):
        target.write(rows)
    return f"Mapped with Autodesk Maya {response['maya_version']}"


def shelf_edges(context, action, executable):
    use_vert, use_edge, use_face = context.tool_settings.mesh_select_mode
    mesh_selections = []
    for obj in edit_objects(context):
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        bm.faces.index_update()
        components = {
            "verts": [v.index for v in bm.verts if use_vert and v.select and not v.hide],
            "edges": [tuple(sorted(v.index for v in e.verts)) for e in bm.edges
                      if use_edge and e.select and not e.hide and e.link_faces],
            "faces": [f.index for f in bm.faces if use_face and f.select and not f.hide],
        }
        if not bm.faces or not any(components.values()):
            continue
        target = make_target(obj, [v.co for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces],
                             [], bm)
        target.payload["components"] = components
        visible = {tuple(sorted(v.index for v in edge.verts)): edge for edge in bm.edges if not edge.hide}
        mesh_selections.append((target, visible))
    if not mesh_selections:
        raise ValueError("Select mesh components on faces")
    response = run_engine(executable, {
        "edge_action": action, "meshes": [target.payload for target, _ in mesh_selections],
    })
    rows = response["edges"]
    if len(rows) != len(mesh_selections):
        raise ValueError("Maya did not return all mesh selections")
    bpy.ops.mesh.select_all(action='DESELECT')
    context.tool_settings.mesh_select_mode = (False, True, False)
    for (target, visible), row in zip(mesh_selections, rows):
        for pair in row:
            if edge := visible.get(tuple(pair)):
                edge.select_set(True)
        target.bm.select_flush_mode()
        bmesh.update_edit_mesh(target.obj.data, loop_triangles=False, destructive=False)
    return f"Selected edges with Autodesk Maya {response['maya_version']}"
