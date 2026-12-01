"""Extend a mesh selection along the shortest connected component path."""

from collections import deque
from itertools import islice

import bmesh

from . import viewport_shells


def neighbours(element):
    if isinstance(element, bmesh.types.BMFace):
        return (face for edge in element.edges for face in edge.link_faces if not edge.hide)
    if isinstance(element, bmesh.types.BMEdge):
        return (edge for vert in element.verts for edge in vert.link_edges)
    return (edge.other_vert(element) for edge in element.link_edges if not edge.hide)


def shortest_path(first, last):
    previous = {first: None}
    queue = deque([first])
    while queue:
        element = queue.popleft()
        if element == last:
            path = []
            while element is not None:
                path.append(element)
                element = previous[element]
            return path
        for neighbour in neighbours(element):
            if not neighbour.hide and neighbour not in previous:
                previous[neighbour] = element
                queue.append(neighbour)
    return []


def selected(element):
    return element is not None and element.select and not element.hide


def select_path(context, obj, mesh, first, last):
    path = shortest_path(first, last)
    if not path:
        return False
    for element in path:
        element.select_set(True)
    mesh.select_flush_mode()
    if isinstance(last, bmesh.types.BMFace):
        mesh.faces.active = last
    if last in mesh.select_history:
        mesh.select_history.remove(last)
    mesh.select_history.add(last)
    if context.tool_settings.use_uv_select_sync and mesh.loops.layers.uv.active is not None:
        mesh.uv_select_sync_from_mesh()
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return True


def pick_face_path(context, coords):
    """Select from the last selected face to the face under the pointer."""
    obj, mesh, last = viewport_shells.pick_face(context, coords)
    if last is None:
        return False
    # Some Blender tool keymaps select the destination on the first press of a double-click.
    first = next((face for face in reversed(list(mesh.select_history))
                  if isinstance(face, bmesh.types.BMFace) and face != last and selected(face)), None)
    if first is None and mesh.faces.active != last and selected(mesh.faces.active):
        first = mesh.faces.active
    if first is None and obj.data.total_face_sel - int(last.select) == 1:
        first = next((face for face in mesh.faces if face != last and selected(face)), None)
    return first is not None and select_path(context, obj, mesh, first, last)


def between_selected(context):
    """Fill the path between the last two selected components of the active edit mesh."""
    obj = context.edit_object
    if obj is None or obj.type != 'MESH':
        raise ValueError("Select two mesh components")
    mesh = bmesh.from_edit_mesh(obj.data)
    types = {'VERT': bmesh.types.BMVert, 'EDGE': bmesh.types.BMEdge, 'FACE': bmesh.types.BMFace}
    domains = {types[mode] for mode in mesh.select_mode}
    last_two = list(islice((element for element in reversed(list(mesh.select_history))
                            if type(element) in domains and selected(element)), 2))
    if len(last_two) != 2 or type(last_two[0]) is not type(last_two[1]):
        last_two = []
        for mode, elements, count in (('VERT', mesh.verts, obj.data.total_vert_sel),
                                      ('EDGE', mesh.edges, obj.data.total_edge_sel),
                                      ('FACE', mesh.faces, obj.data.total_face_sel)):
            if mode in mesh.select_mode and count == 2:
                last_two = [element for element in elements if selected(element)]
                if len(last_two) == 2:
                    break
    if len(last_two) != 2:
        raise ValueError("Select two vertices, edges or faces on the same mesh")
    last, first = last_two
    if not select_path(context, obj, mesh, first, last):
        raise ValueError("No connected path between the selected components")
