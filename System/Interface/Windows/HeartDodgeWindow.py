from __future__ import annotations

import math
import random

from PyQt6.QtCore import (
    Qt,
    QRectF,
    QPointF,
    pyqtSignal,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QPainter,
    QKeyEvent,
    QPaintEvent,
    QPainterPath
)

from PyQt6.QtWidgets import (
    QWidget,
    QSizePolicy
)

from System.Common import (
    Dev,
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Widgets

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine,
    WindowAnimator
)

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# Particle Record

class Particle:
    def __init__(
            self,
            position_x: float,
            position_y: float,
            velocity_x: float,
            velocity_y: float,
            lifetime_s: float,
            color:      QColor,
            radius_px:  float
        ) -> None:

        self.position_x = position_x
        self.position_y = position_y
        self.velocity_x = velocity_x
        self.velocity_y = velocity_y
        self.lifetime_s = lifetime_s
        self.max_life_s = lifetime_s
        self.color      = color
        self.radius_px  = radius_px

    def update(self, delta_seconds: float) -> bool:
        self.lifetime_s -= delta_seconds
        self.position_x += self.velocity_x * delta_seconds
        self.position_y += self.velocity_y * delta_seconds

        return self.lifetime_s > 0.0

# Bullet Base

class AttackBullet:
    def __init__(
            self,
            position_x: float,
            position_y: float,
            radius_px:  float = 5.0
        ) -> None:

        self.position_x = position_x
        self.position_y = position_y
        self.radius_px  = radius_px
        self.is_active  = True

    def update(
            self,
            delta_seconds: float,
            bounds_width:  float,
            bounds_height: float
        ) -> None:

        pass

    def check_collision(
            self,
            heart_center_x: float,
            heart_center_y: float,
            heart_radius:   float
        ) -> bool:

        distance = math.hypot(self.position_x - heart_center_x, self.position_y - heart_center_y)

        return distance < (self.radius_px + heart_radius)

    def draw(self, painter: QPainter) -> None:
        pass

# Laser Beam Attack

class LaserBeam(AttackBullet):
    def __init__(
            self,
            coordinate_y: float,
            charge_time:  float = 1.0,
            active_time:  float = 0.5,
            beam_height:  float = 20.0
        ) -> None:

        super().__init__(0.0, coordinate_y, radius_px = beam_height / 2.0)

        self.coordinate_y = coordinate_y
        self.charge_time  = charge_time
        self.active_time  = active_time
        self.beam_height  = beam_height
        self.elapsed      = 0.0

    def update(
            self,
            delta_seconds: float,
            bounds_width:  float,
            bounds_height: float
        ) -> None:

        self.elapsed += delta_seconds

        if self.elapsed >= self.charge_time + self.active_time:
            self.is_active = False

    def is_lethal(self) -> bool:
        return self.charge_time <= self.elapsed < (self.charge_time + self.active_time)

    def check_collision(
            self,
            heart_center_x: float,
            heart_center_y: float,
            heart_radius:   float
        ) -> bool:

        if not self.is_lethal():
            return False

        half_height = self.beam_height / 2.0

        return abs(heart_center_y - self.coordinate_y) < (half_height + heart_radius)

    def draw(self, painter: QPainter) -> None:
        width = float(painter.device().width())

        if self.elapsed < self.charge_time:
            charge_progress = self.elapsed / self.charge_time
            alpha           = int(60 + charge_progress * 130)
            pen             = QPen(QColor(214, 20, 31, alpha), 1.0, Qt.PenStyle.DashLine)

            painter.setPen(pen)
            painter.drawLine(0, int(self.coordinate_y), int(width), int(self.coordinate_y))

            return

        active_progress = (self.elapsed - self.charge_time) / self.active_time
        alpha_beam      = int(255 * (1.0 - active_progress * 0.35))
        rect            = QRectF(0.0, self.coordinate_y - self.beam_height / 2.0, width, self.beam_height)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(214, 20, 31, alpha_beam))
        painter.drawRect(rect)

        core_height = self.beam_height * 0.4
        core_rect   = QRectF(0.0, self.coordinate_y - core_height / 2.0, width, core_height)

        painter.setBrush(QColor(255, 255, 255, alpha_beam))
        painter.drawRect(core_rect)

# Shard Bullet

class KineticShard(AttackBullet):
    def __init__(
            self,
            position_x: float,
            position_y: float,
            velocity_x: float,
            velocity_y: float,
            color:      QColor
        ) -> None:

        super().__init__(position_x, position_y, radius_px = 6.0)

        self.velocity_x = velocity_x
        self.velocity_y = velocity_y
        self.color      = color
        self.angle_deg  = math.degrees(math.atan2(velocity_y, velocity_x))

    def update(
            self,
            delta_seconds: float,
            bounds_width:  float,
            bounds_height: float
        ) -> None:

        self.position_x += self.velocity_x * delta_seconds
        self.position_y += self.velocity_y * delta_seconds

        margin = 35.0

        if (
            self.position_x < -margin or
            self.position_x > bounds_width + margin or
            self.position_y < -margin or
            self.position_y > bounds_height + margin
        ):
            self.is_active = False

    def draw(self, painter: QPainter) -> None:
        painter.save()
        painter.translate(self.position_x, self.position_y)
        painter.rotate(self.angle_deg)

        path = QPainterPath()
        path.moveTo(9.0, 0.0)
        path.lineTo(-7.0, -4.5)
        path.lineTo(-3.0, 0.0)
        path.lineTo(-7.0, 4.5)
        path.closeSubpath()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.color)
        painter.drawPath(path)

        painter.restore()

# Expanding Shockwave Ring

class PulseShockwave(AttackBullet):
    def __init__(
            self,
            origin_x:       float,
            origin_y:       float,
            expand_speed:   float = 130.0,
            gap_angle_rad:  float = 0.0,
            gap_spread_rad: float = 0.95
        ) -> None:

        super().__init__(origin_x, origin_y, radius_px = 2.0)

        self.origin_x       = origin_x
        self.origin_y       = origin_y
        self.current_radius = 2.0
        self.expand_speed   = expand_speed
        self.gap_angle_rad  = gap_angle_rad
        self.gap_spread_rad = gap_spread_rad
        self.thickness      = 4.5

    def update(
            self,
            delta_seconds: float,
            bounds_width:  float,
            bounds_height: float
        ) -> None:

        self.current_radius += self.expand_speed * delta_seconds
        max_dimension        = math.hypot(bounds_width, bounds_height)

        if self.current_radius > max_dimension * 0.85:
            self.is_active = False

    def check_collision(
            self,
            heart_center_x: float,
            heart_center_y: float,
            heart_radius:   float
        ) -> bool:

        distance = math.hypot(heart_center_x - self.origin_x, heart_center_y - self.origin_y)

        if abs(distance - self.current_radius) > (self.thickness + heart_radius):
            return False

        angle_to_heart = math.atan2(heart_center_y - self.origin_y, heart_center_x - self.origin_x)
        difference     = abs((angle_to_heart - self.gap_angle_rad + math.pi) % (2.0 * math.pi) - math.pi)

        if difference < self.gap_spread_rad / 2.0:
            return False

        return True

    def draw(self, painter: QPainter) -> None:
        span_deg  = math.degrees(math.pi * 2.0 - self.gap_spread_rad)
        start_deg = math.degrees(self.gap_angle_rad + self.gap_spread_rad / 2.0)

        pen = QPen(QColor(Styles.Colors.NothingAccent), self.thickness)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)

        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        bounding_rect = QRectF(
            self.origin_x - self.current_radius,
            self.origin_y - self.current_radius,
            self.current_radius * 2.0,
            self.current_radius * 2.0
        )

        painter.drawArc(bounding_rect, int(start_deg * 16), int(span_deg * 16))

# Procedural Gigantic Glyph Blaster

class GlyphCannonBlaster(AttackBullet):
    def __init__(
            self,
            target_x:       float,
            target_y:       float,
            angle_rad:      float,
            beam_thickness: float = 70.0
        ) -> None:

        super().__init__(target_x, target_y, radius_px = 30.0)

        self.target_x       = target_x
        self.target_y       = target_y
        self.angle_rad      = angle_rad
        self.beam_thickness = beam_thickness

        self.charge_time = 0.95
        self.fire_time   = 0.60
        self.elapsed     = 0.0

        self.has_fired   = False
        self.recoil_dist = 0.0

    def update(
            self,
            delta_seconds: float,
            bounds_width:  float,
            bounds_height: float
        ) -> None:

        self.elapsed += delta_seconds

        if self.elapsed >= self.charge_time and not self.has_fired:
            self.has_fired   = True
            self.recoil_dist = 24.0

        if self.recoil_dist > 0.0:
            self.recoil_dist = max(0.0, self.recoil_dist - delta_seconds * 60.0)

        if self.elapsed >= self.charge_time + self.fire_time:
            self.is_active = False

    def is_firing(self) -> bool:
        return self.charge_time <= self.elapsed < (self.charge_time + self.fire_time)

    def check_collision(
            self,
            heart_center_x: float,
            heart_center_y: float,
            heart_radius:   float
        ) -> bool:

        if not self.is_firing():
            return False

        delta_x = heart_center_x - self.target_x
        delta_y = heart_center_y - self.target_y

        forward_x = math.cos(self.angle_rad)
        forward_y = math.sin(self.angle_rad)

        projected_forward = delta_x * forward_x + delta_y * forward_y

        if projected_forward < 0.0:
            return False

        perpendicular_dist = abs(delta_x * (-forward_y) + delta_y * forward_x)

        return perpendicular_dist < (self.beam_thickness / 2.0 + heart_radius)

    def draw_blaster_head(
            self,
            painter:   QPainter,
            jaw_open:  float,
            vibration: float
        ) -> None:

        painter.save()

        offset_x = random.uniform(-vibration, vibration)
        offset_y = random.uniform(-vibration, vibration)
        painter.translate(offset_x, offset_y)

        base_color = QColor(240, 240, 245)
        border_pen = QPen(QColor(10, 10, 10), 2.5)

        upper_jaw = QPainterPath()
        upper_jaw.moveTo(-20.0, -8.0 - jaw_open)
        upper_jaw.lineTo(15.0, -14.0 - jaw_open)
        upper_jaw.lineTo(40.0, -4.0 - jaw_open)
        upper_jaw.lineTo(10.0, -2.0)
        upper_jaw.closeSubpath()

        lower_jaw = QPainterPath()
        lower_jaw.moveTo(-20.0, 8.0 + jaw_open)
        lower_jaw.lineTo(15.0, 14.0 + jaw_open)
        lower_jaw.lineTo(40.0, 4.0 + jaw_open)
        lower_jaw.lineTo(10.0, 2.0)
        lower_jaw.closeSubpath()

        skull_body = QPainterPath()
        skull_body.moveTo(-35.0, 0.0)
        skull_body.lineTo(-20.0, -20.0)
        skull_body.lineTo(5.0, -16.0)
        skull_body.lineTo(5.0, 16.0)
        skull_body.lineTo(-20.0, 20.0)
        skull_body.closeSubpath()

        painter.setPen(border_pen)
        painter.setBrush(base_color)

        painter.drawPath(skull_body)
        painter.drawPath(upper_jaw)
        painter.drawPath(lower_jaw)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(Styles.Colors.NothingAccent))
        painter.drawEllipse(QPointF(-10.0, -6.0), 4.5, 4.5)
        painter.drawEllipse(QPointF(-10.0, 6.0), 4.5, 4.5)

        painter.restore()

    def draw(self, painter: QPainter) -> None:
        painter.save()
        painter.translate(self.target_x, self.target_y)
        painter.rotate(math.degrees(self.angle_rad))

        recoil_shift_x = -self.recoil_dist
        painter.translate(recoil_shift_x, 0.0)

        if self.elapsed < self.charge_time:
            progress   = self.elapsed / self.charge_time
            jaw_open   = progress * 14.0
            vibration  = progress * 3.5

            self.draw_blaster_head(painter, jaw_open, vibration)

            alpha_line = int(80 + progress * 140)
            target_pen = QPen(QColor(255, 30, 40, alpha_line), 1.5, Qt.PenStyle.DashLine)

            painter.setPen(target_pen)
            painter.drawLine(30, 0, 800, 0)

            core_radius = progress * 12.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(180 * progress)))
            painter.drawEllipse(QPointF(20.0, 0.0), core_radius, core_radius)

            painter.restore()

            return

        active_ratio = (self.elapsed - self.charge_time) / self.fire_time
        jaw_open     = 18.0 + math.sin(active_ratio * math.pi) * 4.0
        vibration    = (1.0 - active_ratio) * 5.0

        self.draw_blaster_head(painter, jaw_open, vibration)

        alpha_beam = int(255 * (1.0 - active_ratio * 0.3))
        half_beam  = self.beam_thickness / 2.0

        beam_rect = QRectF(25.0, -half_beam, 900.0, self.beam_thickness)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(220, 20, 30, alpha_beam))
        painter.drawRect(beam_rect)

        core_height = self.beam_thickness * 0.45
        core_rect   = QRectF(25.0, -core_height / 2.0, 900.0, core_height)
        painter.setBrush(QColor(255, 255, 255, alpha_beam))
        painter.drawRect(core_rect)

        painter.restore()

# Dodge Arena Widget

@Dev.track_ram
class HeartArenaWidget(Lifecycle.LoomAnimationMixin, QWidget):
    player_hit          = pyqtSignal(int)
    player_died         = pyqtSignal()
    wave_completed      = pyqtSignal(int)
    gravity_slammed     = pyqtSignal(float)
    mega_blaster_firing = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.arena_width_px   = 480.0
        self.arena_height_px  = 300.0
        self.heart_position_x = self.arena_width_px / 2.0
        self.heart_position_y = self.arena_height_px / 2.0
        self.heart_velocity_x = 0.0
        self.heart_velocity_y = 0.0

        self.heart_radius_px  = 7.0
        self.heart_speed_px   = 240.0
        self.focus_speed_px   = 115.0

        self.gravity_active   = False
        self.gravity_force    = 600.0
        self.jump_impulse     = -320.0
        self.is_grounded      = False

        self.bullets: list[AttackBullet] = []
        self.particles: list[Particle]   = []
        self.pressed_keys: set[int]      = set()
        self.focus_active                = False

        self.health_points           = 100
        self.maximum_health          = 100
        self.invulnerable_timer_s    = 0.0
        self.invulnerable_duration_s = 0.85
        self.game_running            = False
        self.elapsed_game_s          = 0.0

        self.current_wave_index      = 0
        self.wave_timer_s            = 0.0
        self.wave_duration_s         = 9.0
        self.attack_spawn_timer_s    = 0.0

        self.frame_stopwatch   = QElapsedTimer()
        self.cached_heart_path = self.build_heart_shape(self.heart_radius_px)

        self.setFixedSize(int(self.arena_width_px), int(self.arena_height_px))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    # Geometry Generation

    @staticmethod
    def build_heart_shape(radius: float) -> QPainterPath:
        path  = QPainterPath()
        scale = radius / 10.0

        path.moveTo(0.0, 3.0 * scale)
        path.cubicTo(-6.0 * scale, -4.0 * scale, -11.0 * scale, 2.0 * scale, 0.0, 11.0 * scale)
        path.cubicTo(11.0 * scale, 2.0 * scale, 6.0 * scale, -4.0 * scale, 0.0, 3.0 * scale)
        path.closeSubpath()

        return path

    # Lifecycle

    def start_game(self) -> None:
        self.bullets.clear()
        self.particles.clear()
        self.pressed_keys.clear()

        self.health_points        = self.maximum_health
        self.heart_position_x     = self.arena_width_px / 2.0
        self.heart_position_y     = self.arena_height_px / 2.0
        self.heart_velocity_x     = 0.0
        self.heart_velocity_y     = 0.0
        self.gravity_active       = False
        self.invulnerable_timer_s = 0.0
        self.elapsed_game_s       = 0.0
        self.current_wave_index   = 0
        self.wave_timer_s         = 0.0
        self.attack_spawn_timer_s = 0.0
        self.game_running         = True

        self.frame_stopwatch.restart()
        self.setFocus()
        self.update()

    def stop_game(self) -> None:
        self.game_running   = False
        self.gravity_active = False
        self.update()

    # Spawning Waves

    def trigger_gravity_slam(self) -> None:
        self.gravity_active   = True
        self.heart_velocity_y = 500.0

        tilt_angle = random.choice([-15.0, 15.0])
        self.gravity_slammed.emit(tilt_angle)
        Haptics.ui_haptics.snap()

    def spawn_wave_attacks(self, delta_seconds: float) -> None:
        self.attack_spawn_timer_s -= delta_seconds

        if self.attack_spawn_timer_s > 0.0:
            return

        if self.current_wave_index == 0:
            self.gravity_active       = False
            self.attack_spawn_timer_s = 0.32
            side                      = random.choice(["top", "bottom", "left", "right"])

            if side == "top":
                start_x    = random.uniform(20.0, self.arena_width_px - 20.0)
                start_y    = -10.0
                velocity_x = random.uniform(-40.0, 40.0)
                velocity_y = random.uniform(170.0, 250.0)

            elif side == "bottom":
                start_x    = random.uniform(20.0, self.arena_width_px - 20.0)
                start_y    = self.arena_height_px + 10.0
                velocity_x = random.uniform(-40.0, 40.0)
                velocity_y = random.uniform(-250.0, -170.0)

            elif side == "left":
                start_x    = -10.0
                start_y    = random.uniform(20.0, self.arena_height_px - 20.0)
                velocity_x = random.uniform(170.0, 250.0)
                velocity_y = random.uniform(-40.0, 40.0)

            else:
                start_x    = self.arena_width_px + 10.0
                start_y    = random.uniform(20.0, self.arena_height_px - 20.0)
                velocity_x = random.uniform(-250.0, -170.0)
                velocity_y = random.uniform(-40.0, 40.0)

            color = random.choice([QColor(Styles.Colors.NothingAccent), QColor(255, 255, 255)])
            self.bullets.append(KineticShard(start_x, start_y, velocity_x, velocity_y, color))

        elif self.current_wave_index == 1:
            self.gravity_active       = False
            self.attack_spawn_timer_s = 1.15
            target_y                  = random.uniform(30.0, self.arena_height_px - 30.0)
            self.bullets.append(LaserBeam(target_y, charge_time = 0.75, active_time = 0.35, beam_height = 22.0))

        elif self.current_wave_index == 2:
            if not self.gravity_active:
                self.trigger_gravity_slam()

            self.attack_spawn_timer_s = 0.75

            spawn_side = random.choice([0.0, self.arena_width_px])
            vel_x      = 180.0 if spawn_side == 0.0 else -180.0
            height_y   = self.arena_height_px - 20.0

            self.bullets.append(KineticShard(spawn_side, height_y, vel_x, 0.0, QColor(Styles.Colors.NothingAccent)))

        else:
            self.attack_spawn_timer_s = 1.4

            blaster_x = random.choice([30.0, self.arena_width_px - 30.0])
            blaster_y = random.choice([30.0, self.arena_height_px - 30.0])
            angle     = math.atan2(self.heart_position_y - blaster_y, self.heart_position_x - blaster_x)

            self.bullets.append(GlyphCannonBlaster(blaster_x, blaster_y, angle, beam_thickness = 75.0))
            self.mega_blaster_firing.emit()

    # Physics Loop

    def update_simulation(self) -> None:
        if not self.game_running:
            return

        delta_seconds        = min(0.04, max(0.001, self.frame_stopwatch.restart() / 1000.0))
        self.elapsed_game_s += delta_seconds
        self.wave_timer_s   += delta_seconds

        if self.wave_timer_s >= self.wave_duration_s:
            self.wave_timer_s       = 0.0
            self.current_wave_index = (self.current_wave_index + 1) % 4
            self.wave_completed.emit(self.current_wave_index)

        self.spawn_wave_attacks(delta_seconds)

        if self.invulnerable_timer_s > 0.0:
            self.invulnerable_timer_s -= delta_seconds

        movement_x = 0.0
        movement_y = 0.0

        if Qt.Key.Key_Left in self.pressed_keys or Qt.Key.Key_A in self.pressed_keys:
            movement_x -= 1.0

        if Qt.Key.Key_Right in self.pressed_keys or Qt.Key.Key_D in self.pressed_keys:
            movement_x += 1.0

        current_speed = self.focus_speed_px if self.focus_active else self.heart_speed_px

        if self.gravity_active:
            self.heart_position_x += movement_x * current_speed * delta_seconds
            self.heart_velocity_y += self.gravity_force * delta_seconds
            self.heart_position_y += self.heart_velocity_y * delta_seconds

            floor_level = self.arena_height_px - self.heart_radius_px - 4.0

            if self.heart_position_y >= floor_level:
                self.heart_position_y = floor_level
                self.heart_velocity_y = 0.0
                self.is_grounded      = True

            else:
                self.is_grounded = False

        else:
            if Qt.Key.Key_Up in self.pressed_keys or Qt.Key.Key_W in self.pressed_keys:
                movement_y -= 1.0

            if Qt.Key.Key_Down in self.pressed_keys or Qt.Key.Key_S in self.pressed_keys:
                movement_y += 1.0

            if movement_x != 0.0 and movement_y != 0.0:
                diagonal_norm = 1.0 / 1.4142
                movement_x   *= diagonal_norm
                movement_y   *= diagonal_norm

            self.heart_position_x += movement_x * current_speed * delta_seconds
            self.heart_position_y += movement_y * current_speed * delta_seconds

        half_heart            = self.heart_radius_px + 2.0
        self.heart_position_x = max(half_heart, min(self.arena_width_px - half_heart, self.heart_position_x))
        self.heart_position_y = max(half_heart, min(self.arena_height_px - half_heart, self.heart_position_y))

        active_bullets: list[AttackBullet] = []

        for bullet in self.bullets:
            bullet.update(delta_seconds, self.arena_width_px, self.arena_height_px)

            if not bullet.is_active:
                continue

            active_bullets.append(bullet)

            if self.invulnerable_timer_s <= 0.0:
                effective_radius = self.heart_radius_px * (0.55 if self.focus_active else 0.85)

                if bullet.check_collision(self.heart_position_x, self.heart_position_y, effective_radius):
                    damage = 28 if isinstance(bullet, GlyphCannonBlaster) else 18
                    self.take_damage(damage)

        self.bullets = active_bullets

        alive_particles: list[Particle] = []

        for particle in self.particles:
            if particle.update(delta_seconds):
                alive_particles.append(particle)

        self.particles = alive_particles
        self.update()

    # Damage Mechanics

    def take_damage(self, damage_amount: int) -> None:
        self.health_points        = max(0, self.health_points - damage_amount)
        self.invulnerable_timer_s = self.invulnerable_duration_s

        self.spawn_hit_burst(self.heart_position_x, self.heart_position_y)
        self.player_hit.emit(self.health_points)

        if self.health_points <= 0:
            self.stop_game()
            self.player_died.emit()

    def spawn_hit_burst(
            self,
            origin_x: float,
            origin_y: float
        ) -> None:

        for _ in range(18):
            angle = random.uniform(0.0, math.tau)
            speed = random.uniform(70.0, 220.0)
            vx    = math.cos(angle) * speed
            vy    = math.sin(angle) * speed

            self.particles.append(
                Particle(
                    position_x = origin_x,
                    position_y = origin_y,
                    velocity_x = vx,
                    velocity_y = vy,
                    lifetime_s = random.uniform(0.25, 0.50),
                    color      = QColor(Styles.Colors.NothingAccent),
                    radius_px  = random.uniform(2.0, 3.5)
                )
            )

    # Render

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        border_color = QColor(0, 180, 255) if self.gravity_active else QColor(Styles.Colors.GlassBorder)
        painter.setPen(QPen(border_color, 2.5))
        painter.setBrush(QColor(16, 16, 18, 235))
        painter.drawRoundedRect(QRectF(1.0, 1.0, self.arena_width_px - 2.0, self.arena_height_px - 2.0), 14.0, 14.0)

        for bullet in self.bullets:
            bullet.draw(painter)

        for particle in self.particles:
            alpha   = max(0, min(255, int(255 * (particle.lifetime_s / particle.max_life_s))))
            p_color = QColor(particle.color)
            p_color.setAlpha(alpha)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p_color)
            painter.drawEllipse(
                QPointF(particle.position_x, particle.position_y),
                particle.radius_px,
                particle.radius_px
            )

        should_draw_heart = True

        if self.invulnerable_timer_s > 0.0:
            should_draw_heart = (int(self.invulnerable_timer_s * 20.0) % 2) == 0

        if should_draw_heart and self.health_points > 0:
            painter.save()
            painter.translate(self.heart_position_x, self.heart_position_y)

            heart_color = QColor(0, 180, 255) if self.gravity_active else QColor(Styles.Colors.NothingAccent)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(heart_color)
            painter.drawPath(self.cached_heart_path)

            if self.focus_active:
                painter.setBrush(QColor(255, 255, 255, 240))
                painter.drawEllipse(QPointF(0.0, 4.0), 2.5, 2.5)

            painter.restore()

        painter.end()

    # User Input

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        self.pressed_keys.add(key)

        if key in (Qt.Key.Key_Up, Qt.Key.Key_W) and self.gravity_active and self.is_grounded:
            self.heart_velocity_y = self.jump_impulse
            self.is_grounded      = False
            Haptics.ui_haptics.step()

        if key == Qt.Key.Key_Space:
            self.focus_active = True

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        self.pressed_keys.discard(key)

        if key == Qt.Key.Key_Space:
            self.focus_active = False

        super().keyReleaseEvent(event)

# Heart Dodge Window

@Dev.track_ram
class HeartDodgeWindow(FloatingWindowGPU):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title                      = "Determination",
            parent                     = parent,
            max_tilt_angle             = 10,
            enable_audioplayer_effects = False
        )

        self.window_animator = WindowAnimator.WindowAnimator.get()

        self.setup_ui()
        self.connect_signals()

        self.game_timer_connected = False

    def setup_ui(self) -> None:
        self.arena = HeartArenaWidget(self)

        self.hud_label = Widgets.DescriptionLabel("HP: 100/100  |  WAVE 1  |  SURVIVE", 480)
        self.hud_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.instructions_label = Widgets.DescriptionLabel(
            "Use `WASD` / `Arrows` to dodge. Press `Space` for Focus (slow & micro hitbox).",
            480
        )
        self.instructions_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.action_button = Widgets.NothingButton("Start")
        self.action_button.clicked.connect(self.toggle_game_state)

        self.content_layout.addWidget(self.hud_label)
        self.content_layout.addWidget(self.arena)
        self.content_layout.addWidget(self.instructions_label)
        self.content_layout.addWidget(self.action_button)

    def connect_signals(self) -> None:
        self.arena.player_hit.connect(self.on_player_hit)
        self.arena.player_died.connect(self.on_player_died)
        self.arena.wave_completed.connect(self.on_wave_completed)
        self.arena.gravity_slammed.connect(self.on_gravity_slammed)
        self.arena.mega_blaster_firing.connect(self.on_mega_blaster_firing)

    # Cinematic Reactions

    def on_player_hit(self, current_health: int) -> None:
        self.hud_label.setText(f"HP: {current_health}/100  |  WAVE {self.arena.current_wave_index + 1}")

        self.set_rect_color(0.38, 0.08, 0.08, 1.0, duration_ms = 40)
        self.set_border_color(1.0, 0.15, 0.15, 1.0, duration_ms = 40)

        self.shake_for(180)
        self.pulse_title(1.25, 120)

        if self.window_animator is not None:
            jolt_x = float(random.choice([-35.0, 35.0]))
            jolt_y = float(random.choice([-25.0, 25.0]))

            self.window_animator.offset_x_handle.play_curve(
                keyframes       = [(0.0, jolt_x), (1.0, 0.0)],
                duration_ms     = 240,
                easing_function = LoomEngine.Easing.ease_out_expo
            )

            self.window_animator.offset_y_handle.play_curve(
                keyframes       = [(0.0, jolt_y), (1.0, 0.0)],
                duration_ms     = 240,
                easing_function = LoomEngine.Easing.ease_out_expo
            )

            if current_health <= 35:
                window_center = self.rect().center()
                self.window_animator.trigger_glass_shatter(window_center.x(), window_center.y())

        self.set_rect_color(0.17, 0.17, 0.17, 1.0, duration_ms = 220)
        self.set_border_color(0.25, 0.25, 0.25, 1.0, duration_ms = 220)

    def on_mega_blaster_firing(self) -> None:
        self.pulse_title(1.4, 250)
        self.shake_for(550)

        self.set_border_color(1.0, 0.2, 0.2, 1.0, duration_ms = 80)
        self.set_border_color(0.25, 0.25, 0.25, 1.0, duration_ms = 400)

        if self.window_animator is not None:
            self.window_animator.rotation_x_handle.play_curve(
                keyframes       = [(0.0, -14.0), (1.0, 0.0)],
                duration_ms     = 450,
                easing_function = LoomEngine.Easing.bouncy
            )

            self.window_animator.scale_handle.play_curve(
                keyframes       = [(0.0, 1.08), (1.0, 1.0)],
                duration_ms     = 400,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

    def on_gravity_slammed(self, tilt_angle: float) -> None:
        self.pulse_title(1.3, 200)

        self.set_border_color(0.0, 0.75, 1.0, 1.0, duration_ms = 80)
        self.set_border_color(0.25, 0.25, 0.25, 1.0, duration_ms = 400)

        if self.window_animator is not None:
            self.window_animator.rotation_z_handle.play_curve(
                keyframes       = [(0.0, tilt_angle), (1.0, 0.0)],
                duration_ms     = 650,
                easing_function = LoomEngine.Easing.bouncy
            )

            self.window_animator.offset_y_handle.play_curve(
                keyframes       = [(0.0, 35.0), (1.0, 0.0)],
                duration_ms     = 380,
                easing_function = LoomEngine.Easing.bouncy
            )

    def on_player_died(self) -> None:
        self.hud_label.setText("YOU DIED. Stay determined.")
        self.action_button.setText("Retry")
        self.action_button.setEnabled(True)
        self.disconnect_loop()

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.0), (0.2, 0.92), (1.0, 1.0)],
            duration_ms     = 400,
            easing_function = LoomEngine.Easing.bouncy
        )

        self.shake_for(300)

    def on_wave_completed(self, next_wave_index: int) -> None:
        wave_names = ["KINETIC RAIN", "LASER SWEEP", "BLUE SLAM", "MEGA BLASTER"]
        wave_title = wave_names[next_wave_index % len(wave_names)]

        self.hud_label.setText(f"HP: {self.arena.health_points}/100  |  {wave_title}")
        self.pulse_title(1.2, 200)
        self.wobble()

    def toggle_game_state(self) -> None:
        if self.arena.game_running:
            return

        self.action_button.setText("Survive...")
        self.action_button.setEnabled(False)
        self.hud_label.setText("HP: 100/100  |  WAVE 1")

        self.arena.start_game()
        self.connect_loop()

    def connect_loop(self) -> None:
        if not self.game_timer_connected:
            LoomEngine.ui_engine.updated.connect(self.arena.update_simulation)
            self.game_timer_connected = True

    def disconnect_loop(self) -> None:
        if self.game_timer_connected:
            LoomEngine.ui_engine.updated.disconnect(self.arena.update_simulation)
            self.game_timer_connected = False

    def really_close(self) -> None:
        self.arena.stop_game()
        self.disconnect_loop()

        if self.window_animator is not None:
            self.window_animator.reset(duration_ms = 180)

        super().really_close()