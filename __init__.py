bl_info = {
    "name": "Hide Steps",
    "author": "CGVIKI|ViktorStankovic",
    "version": (2, 9, 0),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Hide Steps",
    "description": "Automatic Hide Steps and saved Hide Sets, incremental Hide/-Unhide",
    "category": "3D View",
}

import bpy
import bmesh
import json

from bpy.types import Operator, Panel, PropertyGroup, UIList
from bpy.props import (
    StringProperty,
    CollectionProperty,
    IntProperty,
    BoolProperty,
)


# ============================================================
# HELPERS
# ============================================================

def get_mode(context):
    if context.mode == "EDIT_MESH":
        return "EDIT"
    if context.mode == "SCULPT":
        return "SCULPT"
    return "OBJECT"


def get_edit_meshes(context):
    objects = getattr(context, "objects_in_mode_unique_data", None)

    if objects:
        return [obj for obj in objects if obj.type == "MESH"]

    obj = context.active_object
    return [obj] if obj and obj.type == "MESH" else []


def unique_name(collection, base):
    base = base.strip() or "Hide Set"
    names = {item.name for item in collection}

    if base not in names:
        return base

    number = 2
    while f"{base} {number}" in names:
        number += 1

    return f"{base} {number}"


def get_object_hide_label(context, unselected):
    names = []

    for obj in context.view_layer.objects:
        if obj.hide_get(view_layer=context.view_layer):
            continue

        selected = obj.select_get(view_layer=context.view_layer)

        if selected != unselected:
            names.append(obj.name)

    if not names:
        return "Hide: Selection"

    label = ", ".join(names[:3])

    if len(names) > 3:
        label += f", +{len(names) - 3}"

    return (
        "Hide unselected: " if unselected else "Hide: "
    ) + label


def get_active_object_name(context):
    obj = context.view_layer.objects.active
    return obj.name if obj else ""


def set_active_object(context, obj):
    if obj is None:
        raise RuntimeError("The required object no longer exists.")

    if obj.name not in context.view_layer.objects:
        raise RuntimeError(
            f"Object '{obj.name}' is not in the current view layer."
        )

    # Leave the current non-object mode before changing selection.
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    for selected_obj in list(context.selected_objects):
        selected_obj.select_set(False)

    obj.hide_set(False, view_layer=context.view_layer)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def switch_to_saved_mode(context, state):
    """Switch to the mode stored in a Hide Set before restoring it."""
    mode = state.get("mode", "OBJECT")
    meshes = state.get("meshes", {})
    saved_active_name = state.get("active_object", "")

    if mode == "OBJECT":
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        return

    # Prefer the original active object if it still exists.
    active_obj = (
        context.view_layer.objects.get(saved_active_name)
        if saved_active_name
        else None
    )

    # Otherwise choose the first saved mesh that still exists.
    if active_obj is None or active_obj.type != "MESH":
        active_obj = None

        for name in meshes:
            candidate = context.view_layer.objects.get(name)
            if candidate and candidate.type == "MESH":
                active_obj = candidate
                break

    if active_obj is None:
        raise RuntimeError(
            f"Cannot switch to {mode} Mode: "
            "no saved mesh object is available."
        )

    set_active_object(context, active_obj)

    if mode == "EDIT":
        # Select other saved meshes as well, where available.
        for name in meshes:
            obj = context.view_layer.objects.get(name)
            if obj and obj.type == "MESH":
                obj.hide_set(False, view_layer=context.view_layer)
                obj.select_set(True)

        context.view_layer.objects.active = active_obj

        if context.mode != "EDIT_MESH":
            bpy.ops.object.mode_set(mode="EDIT")

    elif mode == "SCULPT":
        if context.mode != "SCULPT":
            bpy.ops.object.mode_set(mode="SCULPT")

    else:
        raise RuntimeError(f"Unsupported saved mode: {mode}")


# ============================================================
# SNAPSHOTS
# ============================================================

def take_snapshot(context):
    mode = get_mode(context)

    state = {
        "mode": mode,
        "active_object": get_active_object_name(context),
    }

    if mode == "OBJECT":
        state["hidden"] = [
            obj.name
            for obj in context.view_layer.objects
            if obj.hide_get(view_layer=context.view_layer)
        ]
        return state

    meshes = {}

    for obj in get_edit_meshes(context):
        if mode == "EDIT":
            bm = bmesh.from_edit_mesh(obj.data)

            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()

            bm.verts.index_update()
            bm.edges.index_update()
            bm.faces.index_update()

            meshes[obj.name] = {
                "verts": [
                    v.index for v in bm.verts if v.hide
                ],
                "edges": [
                    e.index for e in bm.edges if e.hide
                ],
                "faces": [
                    f.index for f in bm.faces if f.hide
                ],
            }

        elif mode == "SCULPT":
            polygons = obj.data.polygons

            if (
                len(polygons)
                and not hasattr(polygons[0], "hide")
            ):
                raise RuntimeError(
                    "Sculpt hide data is not available for this mesh."
                )

            meshes[obj.name] = {
                "faces": [
                    p.index
                    for p in polygons
                    if getattr(p, "hide", False)
                ],
            }

    state["meshes"] = meshes
    return state


def restore_snapshot(context, state, switch_mode=False):
    saved_mode = state.get("mode", "OBJECT")

    if switch_mode:
        switch_to_saved_mode(context, state)

    current_mode = get_mode(context)

    if saved_mode != current_mode:
        raise RuntimeError(
            f"Saved mode: {saved_mode}; current mode: {current_mode}. "
            "Switch to the saved mode before restoring this state."
        )

    if saved_mode == "OBJECT":
        hidden = set(state.get("hidden", []))

        for obj in context.view_layer.objects:
            obj.hide_set(
                obj.name in hidden,
                view_layer=context.view_layer,
            )

        return

    meshes = state.get("meshes", {})

    for obj in get_edit_meshes(context):
        saved = meshes.get(obj.name)

        if saved is None:
            continue

        if saved_mode == "EDIT":
            bm = bmesh.from_edit_mesh(obj.data)

            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()

            bm.verts.index_update()
            bm.edges.index_update()
            bm.faces.index_update()

            for sequence in (
                bm.verts,
                bm.edges,
                bm.faces,
            ):
                for elem in sequence:
                    elem.hide = False

            for key, sequence in (
                ("verts", bm.verts),
                ("edges", bm.edges),
                ("faces", bm.faces),
            ):
                for index in saved.get(key, []):
                    if 0 <= index < len(sequence):
                        sequence[index].hide = True

            bmesh.update_edit_mesh(
                obj.data,
                loop_triangles=False,
                destructive=False,
            )

        elif saved_mode == "SCULPT":
            hidden_faces = set(saved.get("faces", []))

            for polygon in obj.data.polygons:
                polygon.hide = polygon.index in hidden_faces

            obj.data.update()


# ============================================================
# HIDE STEPS
# ============================================================

def add_step(context, state, label):
    item = context.scene.hs_steps.add()
    item.name = label
    item.state = json.dumps(state)
    context.scene.hs_step_index = len(context.scene.hs_steps) - 1


class HS_OT_hide(Operator):
    bl_idname = "hide_steps.hide"
    bl_label = "Hide"
    bl_description = "Hide elements and record the previous visibility state"
    bl_options = {"REGISTER", "UNDO"}

    unselected: BoolProperty(default=False)

    def execute(self, context):
        mode = get_mode(context)

        try:
            before = take_snapshot(context)

            if mode == "OBJECT":
                label = get_object_hide_label(context, self.unselected)

                for obj in context.view_layer.objects:
                    selected = obj.select_get(
                        view_layer=context.view_layer
                    )

                    if selected != self.unselected:
                        obj.hide_set(
                            True,
                            view_layer=context.view_layer,
                        )

            elif mode == "EDIT":
                label = (
                    "Hide unselected elements"
                    if self.unselected
                    else "Hide selected elements"
                )

                select_mode = context.tool_settings.mesh_select_mode

                domain = (
                    "verts" if select_mode[0]
                    else "edges" if select_mode[1]
                    else "faces"
                )

                for obj in get_edit_meshes(context):
                    bm = bmesh.from_edit_mesh(obj.data)
                    sequence = getattr(bm, domain)

                    targets = [
                        elem for elem in sequence
                        if not elem.hide
                        and (
                            not elem.select
                            if self.unselected
                            else elem.select
                        )
                    ]

                    for elem in targets:
                        elem.hide_set(True)

                    bmesh.update_edit_mesh(
                        obj.data,
                        loop_triangles=False,
                        destructive=False,
                    )

            elif mode == "SCULPT":
                label = (
                    "Sculpt: Hide unselected"
                    if self.unselected
                    else "Sculpt: Hide"
                )

                result = bpy.ops.sculpt.hide_show(
                    action="HIDE",
                    area="OUTSIDE" if self.unselected else "INSIDE",
                )

                if "FINISHED" not in result:
                    return {"CANCELLED"}

            after = take_snapshot(context)

            if before != after:
                add_step(context, before, label)

            return {"FINISHED"}

        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class HS_OT_previous_step(Operator):
    bl_idname = "hide_steps.previous_step"
    bl_label = "Previous Hide Step"
    bl_description = "Restore one previous visibility state"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        mode = get_mode(context)

        index = -1

        for i in range(len(scene.hs_steps) - 1, -1, -1):
            try:
                state = json.loads(scene.hs_steps[i].state)
            except (ValueError, TypeError):
                continue

            if state.get("mode") == mode:
                index = i
                break

        if index == -1:
            self.report({"INFO"}, "Root Hide Layer Reached!")
            return {"FINISHED"}

        item = scene.hs_steps[index]
        restored_name = item.name

        try:
            restore_snapshot(context, json.loads(item.state))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene.hs_steps.remove(index)
        scene.hs_step_index = min(
            max(0, index - 1),
            max(0, len(scene.hs_steps) - 1),
        )

        self.report({"INFO"}, f"Restored: {restored_name}")
        return {"FINISHED"}


class HS_OT_clear_steps(Operator):
    bl_idname = "hide_steps.clear_steps"
    bl_label = "Clear Hide Steps"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        context.scene.hs_steps.clear()
        context.scene.hs_step_index = 0
        self.report({"INFO"}, "Hide Steps history cleared.")
        return {"FINISHED"}


# ============================================================
# HIDE SETS
# ============================================================

class HS_OT_save_set(Operator):
    bl_idname = "hide_steps.save_set"
    bl_label = "Save Hide Set"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Name", default="Hide Set")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            state = take_snapshot(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        set_name = unique_name(scene.hs_sets, self.name)

        item = scene.hs_sets.add()
        item.name = set_name
        item.state = json.dumps(state)

        scene.hs_set_index = len(scene.hs_sets) - 1

        self.report({"INFO"}, f"Saved Hide Set: {set_name}")
        return {"FINISHED"}


class HS_OT_load_set(Operator):
    bl_idname = "hide_steps.load_set"
    bl_label = "Load Hide Set"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene

        if not scene.hs_sets:
            self.report({"WARNING"}, "No Hide Sets saved.")
            return {"CANCELLED"}

        index = min(
            max(scene.hs_set_index, 0),
            len(scene.hs_sets) - 1,
        )

        item = scene.hs_sets[index]
        set_name = item.name

        try:
            state = json.loads(item.state)

            # Unlike Previous Step, Load Set automatically changes mode.
            restore_snapshot(
                context,
                state,
                switch_mode=True,
            )

        except Exception as exc:
            self.report({"ERROR"}, f"Could not load '{set_name}': {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Loaded Hide Set: {set_name}")
        return {"FINISHED"}


class HS_OT_delete_set(Operator):
    bl_idname = "hide_steps.delete_set"
    bl_label = "Delete Hide Set"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene

        if not scene.hs_sets:
            self.report({"WARNING"}, "No Hide Sets to delete.")
            return {"CANCELLED"}

        index = min(
            max(scene.hs_set_index, 0),
            len(scene.hs_sets) - 1,
        )

        deleted_name = scene.hs_sets[index].name
        scene.hs_sets.remove(index)

        scene.hs_set_index = min(
            index,
            max(0, len(scene.hs_sets) - 1),
        )

        self.report({"INFO"}, f"Deleted Hide Set: {deleted_name}")
        return {"FINISHED"}


# ============================================================
# DATA
# ============================================================

class HS_Step(PropertyGroup):
    name: StringProperty(name="Step", default="Hide")
    state: StringProperty(name="Snapshot", default="{}")


class HS_Set(PropertyGroup):
    name: StringProperty(name="Set", default="Hide Set")
    state: StringProperty(name="Snapshot", default="{}")


class HS_UL_steps(UIList):
    def draw_item(
        self, context, layout, data, item, icon,
        active_data, active_propname, index,
    ):
        layout.label(text=item.name, icon="HIDE_ON")


class HS_UL_sets(UIList):
    def draw_item(
        self, context, layout, data, item, icon,
        active_data, active_propname, index,
    ):
        layout.label(text=item.name, icon="BOOKMARKS")


# ============================================================
# PANEL
# ============================================================

class HS_PT_panel(Panel):
    bl_label = "Hide Steps"
    bl_idname = "HS_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Hide Steps"

    def draw_header(self, context):
        self.layout.label(text="", icon="SELECT_EXTEND")

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        heading = layout.row()
        heading.alignment = "CENTER"
        heading.label(text="Hide Steps", icon="RECOVER_LAST")

        box = layout.box()

        box.operator(
            "hide_steps.previous_step",
            text="Previous Step (Alt+H)",
            icon="LOOP_BACK",
        )

        row = box.row(align=True)

        op = row.operator(
            "hide_steps.hide",
            text="Hide Selected",
            icon="HIDE_ON",
        )
        op.unselected = False

        op = row.operator(
            "hide_steps.hide",
            text="Hide Unselected",
            icon="HIDE_OFF",
        )
        op.unselected = True

        if scene.hs_steps:
            box.template_list(
                "HS_UL_steps", "",
                scene, "hs_steps",
                scene, "hs_step_index",
                rows=4,
            )

            box.operator(
                "hide_steps.clear_steps",
                text="Clear Hide Steps",
                icon="TRASH",
            )
        else:
            box.label(text="No Hide Steps yet.")

        row = layout.row()
        row.prop(
            scene,
            "hs_sets_expanded",
            text="Hide Sets",
            icon=(
                "TRIA_DOWN"
                if scene.hs_sets_expanded
                else "TRIA_RIGHT"
            ),
            emboss=False,
        )

        if scene.hs_sets_expanded:
            sets_box = layout.box()

            sets_box.operator(
                "hide_steps.save_set",
                text="Save Current State",
                icon="ADD",
            )

            if scene.hs_sets:
                sets_box.template_list(
                    "HS_UL_sets", "",
                    scene, "hs_sets",
                    scene, "hs_set_index",
                    rows=4,
                )

                row = sets_box.row(align=True)

                row.operator(
                    "hide_steps.load_set",
                    text="Load Set",
                    icon="FILE_REFRESH",
                )

                row.operator(
                    "hide_steps.delete_set",
                    text="Delete",
                    icon="TRASH",
                )
            else:
                sets_box.label(text="No Hide Sets saved yet.")


# ============================================================
# KEYMAPS
# ============================================================

addon_keymaps = []


def register_keymaps():
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon

    if kc is None:
        return

    for name in ("Object Mode", "Mesh", "Sculpt"):
        km = kc.keymaps.new(name=name, space_type="EMPTY")

        kmi = km.keymap_items.new(
            "hide_steps.hide",
            type="H",
            value="PRESS",
        )
        kmi.properties.unselected = False
        addon_keymaps.append((km, kmi))

        kmi = km.keymap_items.new(
            "hide_steps.hide",
            type="H",
            value="PRESS",
            shift=True,
        )
        kmi.properties.unselected = True
        addon_keymaps.append((km, kmi))

        kmi = km.keymap_items.new(
            "hide_steps.previous_step",
            type="H",
            value="PRESS",
            alt=True,
        )
        addon_keymaps.append((km, kmi))


def unregister_keymaps():
    for km, kmi in addon_keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass

    addon_keymaps.clear()


# ============================================================
# REGISTER
# ============================================================

CLASSES = (
    HS_Step,
    HS_Set,
    HS_UL_steps,
    HS_UL_sets,
    HS_OT_hide,
    HS_OT_previous_step,
    HS_OT_clear_steps,
    HS_OT_save_set,
    HS_OT_load_set,
    HS_OT_delete_set,
    HS_PT_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.hs_steps = CollectionProperty(type=HS_Step)
    bpy.types.Scene.hs_step_index = IntProperty(default=0)

    bpy.types.Scene.hs_sets = CollectionProperty(type=HS_Set)
    bpy.types.Scene.hs_set_index = IntProperty(default=0)

    bpy.types.Scene.hs_sets_expanded = BoolProperty(default=False)

    register_keymaps()


def unregister():
    unregister_keymaps()

    for prop in (
        "hs_steps",
        "hs_step_index",
        "hs_sets",
        "hs_set_index",
        "hs_sets_expanded",
    ):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
