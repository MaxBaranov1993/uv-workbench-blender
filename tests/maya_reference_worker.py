"""Run Autodesk's installed UV projection and edge selection commands in a disposable Maya process."""

import json
from pathlib import Path
import sys


def build_mesh(payload, cmds, om):
    faces = payload["faces"]
    mesh = om.MFnMesh()
    mesh.create([om.MPoint(*v) for v in payload["vertices"]], [len(f) for f in faces],
                [vertex for face in faces for vertex in face])
    shape = mesh.fullPathName()
    parent = cmds.listRelatives(shape, parent=True, fullPath=True)[0]
    cmds.xform(parent, matrix=payload["matrix"], worldSpace=True)
    return mesh, shape, parent


def project(request, cmds, om):
    action = request["action"]
    result = []
    for payload in request["meshes"]:
        faces = payload["faces"]
        _, shape, parent = build_mesh(payload, cmds, om)
        targets = [f"{shape}.f[{index}]" for index in payload["selected"]]

        if action == "AUTOMATIC":
            cmds.polyAutoProjection(targets, constructionHistory=False, planes=request["planes"],
                                    optimize=1, scaleMode=1, layout=2, layoutMethod=0,
                                    percentageSpace=request["spacing"], worldSpace=False)
        else:
            options = {"type": "Planar", "constructionHistory": False, "insertBeforeDeformers": True,
                       "imageCenterX": .5, "imageCenterY": .5, "imageScaleU": 1, "imageScaleV": 1, "rotationAngle": 0}
            if action in {"CYLINDER", "SPHERE"}:
                options.update(type={"CYLINDER": "Cylindrical", "SPHERE": "Spherical"}[action], smartFit=True)
            else:
                options["mapDirection"] = request["axis"]
                if request["keep_ratio"] and action in {"PLANAR", "BEST_PLANE"}:
                    options["keepImageRatio"] = True
            cmds.polyProjection(targets, **options)

        selection = om.MSelectionList()
        selection.add(shape)
        mapped = om.MFnMesh(selection.getDagPath(0))
        rows = []
        for index in payload["selected"]:
            if list(mapped.getPolygonVertices(index)) != faces[index]:
                raise ValueError("Maya did not preserve the face vertex order")
            rows.append([mapped.getPolygonUV(index, corner) for corner in range(len(faces[index]))])
        result.append(rows)
        cmds.delete(parent)
    return result


def select_edges(request, cmds, om):
    result = []
    for payload in request["meshes"]:
        mesh, shape, parent = build_mesh(payload, cmds, om)
        edge_ids = {tuple(sorted(mesh.getEdgeVertices(i))): i for i in range(mesh.numEdges)}
        picked = payload["components"]
        faces = [f"{shape}.f[{index}]" for index in picked["faces"]]
        vertices = [f"{shape}.vtx[{index}]" for index in picked["verts"]]
        edges = [f"{shape}.e[{edge_ids[tuple(pair)]}]" for pair in picked["edges"] if tuple(pair) in edge_ids]
        if request["edge_action"] == "CONTIGUOUS":
            if edges:
                cmds.select(edges, replace=True)
                cmds.polySelectConstraint(type=0x8000, propagate=4, max2dAngle=30, max3dAngle=90)
                selection = cmds.ls(selection=True)
                cmds.polySelectConstraint(disable=True)
            else:
                selection = []
        else:
            # Maya's perimeter conversion also finds the border of vertex selections.
            selection = cmds.polyListComponentConversion(faces + vertices + edges, toEdge=True, border=True)
        flattened = cmds.filterExpand(selection, selectionMask=32, expand=True) if selection else []
        result.append([sorted(mesh.getEdgeVertices(int(part.rsplit("[", 1)[-1][:-1])))
                       for part in flattened or []])
        cmds.delete(parent)
    return result


def main(request_path, response_path):
    from maya import standalone
    standalone.initialize(name="python")
    try:
        from maya import cmds
        import maya.api.OpenMaya as om
        request = json.loads(request_path.read_text(encoding="utf-8"))
        response = {"maya_version": cmds.about(version=True)}
        if "edge_action" in request:
            response["edges"] = select_edges(request, cmds, om)
        else:
            response["coordinates"] = project(request, cmds, om)
    except (RuntimeError, ValueError, TypeError, IndexError) as error:
        response = {"error": str(error)}
    finally:
        standalone.uninitialize()
    response_path.write_text(json.dumps(response), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
