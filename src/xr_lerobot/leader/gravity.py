"""Pure-Python URDF static gravity-compensation torque solver (matches RBDL InverseDynamics(q, 0, 0)).

Uses the official leader arm URDF kinematics and inertial parameters with
exact recursive rigid-body statics. Zero external dependencies (stdlib only).
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

# Official arm_record_node.cpp lines 151-152 gravity vectors in each arm's base frame:
#   left_arm_model_->gravity  = Eigen::Vector3d(0.0,  9.81, 0.0);
#   right_arm_model_->gravity = Eigen::Vector3d(0.0, -9.81, 0.0);
OFFICIAL_GRAVITY = {
    "left": (0.0, 9.81, 0.0),
    "right": (0.0, -9.81, 0.0),
}

# Safety torque ceilings for gravity-compensation MIT feedforward (N·m).
# J1-J4 are larger DM4340/DM4310 actuators; J5-J6 are smaller wrist actuators.
TORQUE_LIMITS_NM = (8.0, 8.0, 8.0, 8.0, 2.5, 2.5)
DEFAULT_DAMPING_KD = (0.05, 0.05, 0.05, 0.05, 0.02, 0.02)


def _vec3(text: str | None) -> tuple[float, float, float]:
    if not text:
        return (0.0, 0.0, 0.0)
    parts = [float(v) for v in text.split()]
    if len(parts) != 3 or any(not math.isfinite(v) for v in parts):
        raise ValueError(f"Invalid 3D vector: {text!r}")
    return (parts[0], parts[1], parts[2])


def _rot_rpy(roll: float, pitch: float, yaw: float):
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def _rot_axis_angle(axis: tuple[float, float, float], angle: float):
    ax, ay, az = axis
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    if norm <= 1e-12:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    ux, uy, uz = ax / norm, ay / norm, az / norm
    c = math.cos(angle)
    s = math.sin(angle)
    t = 1.0 - c
    return (
        (t * ux * ux + c, t * ux * uy - s * uz, t * ux * uz + s * uy),
        (t * ux * uy + s * uz, t * uy * uy + c, t * uy * uz - s * ux),
        (t * ux * uz - s * uy, t * uy * uz + s * ux, t * uz * uz + c),
    )


def _mat_mul(a, b):
    return tuple(
        tuple(a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] for j in range(3))
        for i in range(3)
    )


def _mat_vec(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class ArmGravityModel:
    """Static gravity-torque model parsed from a serial-chain URDF."""

    def __init__(self, urdf_path: Path, gravity: tuple[float, float, float]):
        self.urdf_path = Path(urdf_path)
        self.gravity = tuple(float(v) for v in gravity)
        root = ET.parse(self.urdf_path).getroot()

        links: dict[str, tuple[float, tuple[float, float, float]]] = {}
        for link in root.findall("link"):
            name = link.attrib["name"]
            inertial = link.find("inertial")
            if inertial is None:
                links[name] = (0.0, (0.0, 0.0, 0.0))
                continue
            mass_el = inertial.find("mass")
            mass = float(mass_el.attrib["value"]) if mass_el is not None else 0.0
            origin_el = inertial.find("origin")
            com = _vec3(origin_el.attrib.get("xyz") if origin_el is not None else None)
            links[name] = (mass, com)

        children_by_parent: dict[str, list[dict]] = {}
        child_links: set[str] = set()
        for joint in root.findall("joint"):
            parent = joint.find("parent").attrib["link"]
            child = joint.find("child").attrib["link"]
            origin_el = joint.find("origin")
            axis_el = joint.find("axis")
            xyz = _vec3(origin_el.attrib.get("xyz") if origin_el is not None else None)
            rpy = _vec3(origin_el.attrib.get("rpy") if origin_el is not None else None)
            axis = _vec3(axis_el.attrib.get("xyz") if axis_el is not None else "0 0 1")
            children_by_parent.setdefault(parent, []).append({
                "name": joint.attrib["name"],
                "type": joint.attrib["type"],
                "parent": parent,
                "child": child,
                "xyz": xyz,
                "rot_origin": _rot_rpy(*rpy),
                "axis": axis,
            })
            child_links.add(child)

        root_candidates = [name for name in links if name not in child_links]
        if len(root_candidates) != 1:
            raise ValueError(f"Expected 1 root link in {urdf_path}, found {root_candidates}")
        self.root_link = root_candidates[0]
        self.links = links

        # Flatten tree in topological order (parent before child).
        self.chain: list[dict] = []
        self.revolute_indices: list[int] = []
        stack = [self.root_link]
        while stack:
            parent = stack.pop(0)
            for edge in children_by_parent.get(parent, []):
                idx = len(self.chain)
                self.chain.append(edge)
                if edge["type"] in ("revolute", "continuous"):
                    self.revolute_indices.append(idx)
                stack.append(edge["child"])

        # Precompute subtree link names for each revolute joint.
        parent_map = {edge["child"]: edge["parent"] for edge in self.chain}
        self.subtree_links: list[list[str]] = []
        for idx in self.revolute_indices:
            joint_child = self.chain[idx]["child"]
            members = []
            for link_name in links:
                cur = link_name
                while cur is not None:
                    if cur == joint_child:
                        members.append(link_name)
                        break
                    cur = parent_map.get(cur)
            self.subtree_links.append(members)

    def torques(self, positions: list[float] | tuple[float, ...], *, scale: float = 1.0, clamp: bool = True) -> list[float]:
        """Compute static gravity-compensation torques (N·m) for the first len(positions) joints."""
        n_q = len(positions)
        if n_q < 6 or n_q > len(self.revolute_indices):
            raise ValueError(f"Expected 6..{len(self.revolute_indices)} joint positions, got {n_q}")
        q_full = [float(v) for v in positions] + [0.0] * (len(self.revolute_indices) - n_q)
        if any(not math.isfinite(v) for v in q_full):
            raise ValueError("Non-finite joint position in gravity solver")

        ident = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        link_pos: dict[str, tuple[float, float, float]] = {self.root_link: (0.0, 0.0, 0.0)}
        link_rot: dict[str, tuple] = {self.root_link: ident}
        joint_world_pos: list[tuple[float, float, float]] = []
        joint_world_axis: list[tuple[float, float, float]] = []

        rev_counter = 0
        for edge in self.chain:
            p_pos = link_pos[edge["parent"]]
            p_rot = link_rot[edge["parent"]]
            j_pos = _add(p_pos, _mat_vec(p_rot, edge["xyz"]))
            j_rot0 = _mat_mul(p_rot, edge["rot_origin"])
            if edge["type"] in ("revolute", "continuous"):
                q = q_full[rev_counter]
                rev_counter += 1
                axis_w = _mat_vec(j_rot0, edge["axis"])
                axis_norm = math.sqrt(_dot(axis_w, axis_w))
                if axis_norm > 1e-12:
                    axis_w = (axis_w[0] / axis_norm, axis_w[1] / axis_norm, axis_w[2] / axis_norm)
                joint_world_pos.append(j_pos)
                joint_world_axis.append(axis_w)
                c_rot = _mat_mul(j_rot0, _rot_axis_angle(edge["axis"], q))
            else:
                c_rot = j_rot0
            link_pos[edge["child"]] = j_pos
            link_rot[edge["child"]] = c_rot

        # World COM for each link.
        link_com_w: dict[str, tuple[float, float, float]] = {}
        for name, (mass, com_local) in self.links.items():
            if mass > 0.0 and name in link_pos:
                link_com_w[name] = _add(link_pos[name], _mat_vec(link_rot[name], com_local))

        neg_g = (-self.gravity[0], -self.gravity[1], -self.gravity[2])
        result: list[float] = []
        for k in range(n_q):
            pk = joint_world_pos[k]
            ak = joint_world_axis[k]
            tau = 0.0
            for link_name in self.subtree_links[k]:
                mass = self.links[link_name][0]
                if mass <= 0.0 or link_name not in link_com_w:
                    continue
                r = _sub(link_com_w[link_name], pk)
                force = (mass * neg_g[0], mass * neg_g[1], mass * neg_g[2])
                tau += _dot(ak, _cross(r, force))
            tau *= float(scale)
            if clamp and k < len(TORQUE_LIMITS_NM):
                limit = TORQUE_LIMITS_NM[k]
                tau = max(-limit, min(limit, tau))
            result.append(tau)
        return result


class LeaderGravityCompensation:
    """Loads left/right official URDF gravity models for the 6-DOF leader arms."""

    def __init__(self, urdf_dir: Path | None = None):
        if urdf_dir is None:
            urdf_dir = Path(__file__).resolve().parents[3] / "config" / "leader-urdf"
        self.urdf_dir = Path(urdf_dir)
        self.models: dict[str, ArmGravityModel] = {}
        for side, filename in (("left", "damiao_left.urdf"), ("right", "damiao_right.urdf")):
            path = self.urdf_dir / filename
            if path.is_file():
                self.models[side] = ArmGravityModel(path, OFFICIAL_GRAVITY[side])

    @property
    def available(self) -> bool:
        return "left" in self.models and "right" in self.models

    def torques(self, side: str, positions: list[float] | tuple[float, ...], *, scale: float = 1.0, clamp: bool = True) -> list[float]:
        if side not in self.models:
            raise ValueError(f"{side}：缺少官方示教臂重力补偿模型")
        return self.models[side].torques(positions, scale=scale, clamp=clamp)
