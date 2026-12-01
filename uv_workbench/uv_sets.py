"""Manage Blender UV maps and transfer layouts between matching meshes."""

import bmesh
import bpy
from bpy.props import EnumProperty, StringProperty

from mathutils import Vector

from .topology import edit_objects, uv_area


_CLIPBOARD = None
OPERATIONS = {
    'NEW': 'Create Empty UV Set', 'DUPLICATE': 'Duplicate UV Set', 'COPY': 'Copy UVs',
    'PASTE': 'Paste UVs', 'PROPAGATE': 'Propagate UV Set', 'DELETE': 'Delete UV Set',
    'UP': 'Move UV Set Up', 'DOWN': 'Move UV Set Down', 'SHARED': 'Select Shared Instances',
    'LINK': 'Link Active Material to UV Set', 'TEXTURE': 'Auto-load Texture',
}


def face_signature(mesh):
    if not mesh.is_editmode:
        return tuple(tuple(f.vertices) for f in mesh.polygons)
    bm = bmesh.from_edit_mesh(mesh)
    bm.verts.index_update()
    return tuple(tuple(l.vert.index for l in f.loops) for f in bm.faces)


def read_map(mesh, name):
    if not mesh.is_editmode:
        layer = mesh.uv_layers.get(name)
        if layer is None:
            raise ValueError(f"No UV set named {name}")
        data = tuple(tuple((tuple(layer.uv[i].vector), layer.data[i].pin_uv) for i in f.loop_indices)
                     for f in mesh.polygons)
        return face_signature(mesh), data
    bm = bmesh.from_edit_mesh(mesh)
    layer = bm.loops.layers.uv.get(name)
    if layer is None:
        raise ValueError(f"No UV set named {name}")
    faces = face_signature(mesh)
    values = tuple(tuple((tuple(l[layer].uv), l[layer].pin_uv) for l in f.loops) for f in bm.faces)
    return faces, values


def write_map(mesh, name, values, create=False):
    if not mesh.is_editmode:
        layers = mesh.uv_layers
        layer = layers.new(name=name, do_init=False) if create or name not in layers else layers[name]
        if layer is None:
            raise ValueError("Blender could not create a UV map")
        if values is not None:
            for i, f in enumerate(mesh.polygons):
                for j, l in enumerate(f.loop_indices):
                    uv, pin = values[i][j]
                    layer.uv[l].vector = uv
                    if layer.data[l].pin_uv != pin:
                        layer.data[l].pin_uv = pin
        mesh.update()
        return layer.name
    bm = bmesh.from_edit_mesh(mesh)
    layers = bm.loops.layers.uv
    layer = layers.new(name) if create else layers.get(name)
    if layer is None:
        layer = layers.new(name)
    for i, f in enumerate(bm.faces):
        for j, l in enumerate(f.loops):
            uv, pin = values[i][j] if values is not None else ((0, 0), False)
            l[layer].uv = uv
            l[layer].pin_uv = pin
    actual = layer.name
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    return actual


def link_uv_set(obj, name):
    material = obj.active_material
    if not material or not material.node_tree:
        raise ValueError("The active object needs a node-based material")
    nodes = material.node_tree.nodes
    texture = nodes.active
    if texture is None or texture.type != 'TEX_IMAGE':
        textures = [n for n in nodes if n.type == 'TEX_IMAGE' and n.image is not None]
        if len(textures) != 1:
            raise ValueError("Select an Image Texture node in the Shader Editor")
        texture = textures[0]
    socket = texture.inputs['Vector']
    if socket.is_linked:
        node = socket.links[0].from_node
        if node.type != 'UVMAP':
            raise ValueError("The Image Texture already uses a different vector source")
    else:
        node = nodes.new('ShaderNodeUVMap')
        node.location = texture.location + Vector((-205, 0))
        material.node_tree.links.new(node.outputs['UV'], socket)
    node.uv_map = name


class UVW_OT_uv_set(bpy.types.Operator):
    bl_idname = "uv_workbench.uv_set"
    bl_label = "UV Set"
    bl_options = {'UNDO'}

    action: EnumProperty(items=[(key, label, "") for key, label in OPERATIONS.items()])
    name: StringProperty(name="Name", default="UVMap")

    @classmethod
    def poll(cls, context):
        return bool(context.active_object and context.active_object.type == 'MESH')

    @classmethod
    def description(cls, context, properties):
        return OPERATIONS.get(properties.action, cls.bl_label)

    def invoke(self, context, event):
        if self.action in {'NEW', 'DUPLICATE'}:
            obj = context.active_object
            active = obj.data.uv_layers.active if obj and obj.type == 'MESH' else None
            self.name = f"{active.name} Copy" if self.action == 'DUPLICATE' and active else "UVMap"
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        try:
            message = self.run(context)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if message:
            self.report({'INFO'}, message)
        return {'FINISHED'}

    def run(self, context):
        global _CLIPBOARD
        obj = context.active_object
        mesh = obj.data
        layers = mesh.uv_layers
        active = layers.active
        name = active.name if active else ""
        if self.action == 'TEXTURE':
            space = context.space_data
            if space is None or space.type != 'IMAGE_EDITOR':
                area = uv_area(context)
                space = area.spaces.active if area else None
            if space is None or space.type != 'IMAGE_EDITOR':
                raise ValueError("Open a UV Editor to load the texture")
            material = obj.active_material
            if material and material.node_tree:
                textures = [n for n in material.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image]
                if textures:
                    node = material.node_tree.nodes.active
                    if node not in textures:
                        linked = [n for n in textures if any(link.from_node.type == 'UVMAP' and
                                  link.from_node.uv_map == name for link in n.inputs['Vector'].links)]
                        node = linked[0] if linked else textures[0]
                    space.image = node.image
                    return
            raise ValueError("The active material has no assigned image texture")
        if self.action == 'LINK':
            if not name:
                raise ValueError("The mesh has no UV set")
            link_uv_set(obj, name)
            return
        if self.action == 'SHARED':
            peers = [o for o in context.view_layer.objects if o.type == 'MESH' and o.data == mesh]
            if context.mode != 'OBJECT':
                raise ValueError(f"{len(peers)} instances share this mesh. Switch to Object Mode to select them")
            for peer in peers:
                peer.select_set(True)
            return f"Selected {len(peers)} shared instances"
        if not active and self.action not in {'NEW', 'PASTE'}:
            raise ValueError("The active mesh has no UV set")
        if self.action in {'NEW', 'DUPLICATE'}:
            if self.action == 'NEW':
                actual = write_map(mesh, self.name or "UVMap", None, create=True)
                new = layers.get(actual)
            else:
                _, data = read_map(mesh, name)
                actual = write_map(mesh, self.name or name, data, create=True)
                new = layers.get(actual)
                if new is None:
                    raise ValueError("Blender could not create a duplicate UV set")
            layers.active = new
        elif self.action == 'COPY':
            _CLIPBOARD = read_map(mesh, name)
            return f"Copied {len(_CLIPBOARD[0])} faces from {name}"
        elif self.action == 'PASTE':
            if _CLIPBOARD is None:
                raise ValueError("Copy a UV layout first")
            if face_signature(mesh) != _CLIPBOARD[0]:
                raise ValueError("Paste requires the same vertex indices and face corner order")
            write_map(mesh, name or "UVMap", _CLIPBOARD[1])
        elif self.action == 'PROPAGATE':
            count = 0
            objects = edit_objects(context) if mesh.is_editmode else context.selected_objects
            for other in (obj for obj in objects if obj.type == 'MESH'):
                if other.data == mesh:
                    continue
                target = other.data.uv_layers
                if target.get(name) is None:
                    base = target.active
                    values = read_map(other.data, base.name)[1] if base else None
                    write_map(other.data, name, values, create=True)
                target.active = target[name]
                count += 1
            return f"Activated {name} on {count} other edit meshes"
        elif self.action == 'DELETE':
            if mesh.is_editmode:
                bm = bmesh.from_edit_mesh(mesh)
                bm.loops.layers.uv.remove(bm.loops.layers.uv[name])
                bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
            else:
                layers.remove(active)
        elif self.action in {'UP', 'DOWN'}:
            old = layers.active_index
            new = old + (1 if self.action == 'DOWN' else -1)
            if not 0 <= new < len(layers):
                raise ValueError("The UV set is already at the end of the list")
            other = layers[new].name
            _, a = read_map(mesh, name)
            _, b = read_map(mesh, other)
            render_name = next((uv.name for uv in layers if uv.active_render), None)
            layers[old].name = "__uv_workbench_reorder__"
            layers[new].name = name
            layers[old].name = other
            write_map(mesh, name, a)
            write_map(mesh, other, b)
            layers.active_index = new
            if render_name:
                layers[render_name].active_render = True
