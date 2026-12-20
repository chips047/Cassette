from __future__ import annotations

import weakref

from PyQt6.QtCore import QObject

from PyQt6.QtGui import (
    QHideEvent,
    QShowEvent
)

from PyQt6.QtWidgets import QGraphicsItem

from System.Interface.Animation import LoomEngine

# Lifecycle Cleanup

def release_animation_owner(target_object: object) -> None:
    if target_object.destroyed_connection is not None:
        connection                         = target_object.destroyed_connection
        target_object.destroyed_connection = None
        QObject.disconnect(connection)

    if target_object.engine_acquired:
        LoomEngine.ui_engine.release()
        target_object.engine_acquired = False

    LoomEngine.ui_engine.unbind_owner(target_object)

# Widget Animation Mixin

class LoomAnimationMixin:
    engine_acquired: bool

    def __init__(
            self,
            *arguments: object,
            **keywords: object
        ) -> None:

        super().__init__(*arguments, **keywords)

        self.engine_acquired      = False
        weak_self                 = weakref.ref(self)
        self.destroyed_connection = self.destroyed.connect(lambda: LoomAnimationMixin.safe_cleanup(weak_self))

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        if not self.engine_acquired:
            LoomEngine.ui_engine.acquire()
            self.engine_acquired = True

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        if self.engine_acquired:
            LoomEngine.ui_engine.release()
            self.engine_acquired = False

    # Cleanup

    @staticmethod
    def cleanup_object(target_object: LoomAnimationMixin) -> None:
        release_animation_owner(target_object)

    @staticmethod
    def safe_cleanup(weak_self: weakref.ReferenceType[LoomAnimationMixin]) -> None:
        target_object = weak_self()

        if target_object is None:
            return

        release_animation_owner(target_object)

# Graphics Item Animation Mixin

class LoomGraphicsAnimationMixin:
    engine_acquired: bool

    def __init__(
            self,
            *arguments: object,
            **keywords: object
        ) -> None:

        super().__init__(*arguments, **keywords)

        self.engine_acquired      = False
        weak_self                 = weakref.ref(self)
        self.destroyed_connection = self.destroyed.connect(lambda: LoomGraphicsAnimationMixin.safe_cleanup(weak_self))

    # Lease Synchronization

    def sync_engine_lease(self) -> None:
        should_acquire = self.scene() is not None and self.isVisible()

        if should_acquire and not self.engine_acquired:
            LoomEngine.ui_engine.acquire()
            self.engine_acquired = True

            return

        if not should_acquire and self.engine_acquired:
            LoomEngine.ui_engine.release()
            self.engine_acquired = False

    def itemChange(
            self,
            change: QGraphicsItem.GraphicsItemChange,
            value:  object
        ) -> object:

        if change in (
            QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged,
            QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged
        ):
            self.sync_engine_lease()

        return super().itemChange(change, value)

    # Cleanup

    @staticmethod
    def cleanup_object(target_object: LoomGraphicsAnimationMixin) -> None:
        release_animation_owner(target_object)

    @staticmethod
    def safe_cleanup(weak_self: weakref.ReferenceType[LoomGraphicsAnimationMixin]) -> None:
        target_object = weak_self()

        if target_object is None:
            return

        release_animation_owner(target_object)