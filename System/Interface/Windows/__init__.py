from __future__ import annotations

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

from System.Interface.Windows.Helpers import (
    build_column,
    make_time_textbox,
    make_fade_textbox
)

from System.Interface.Windows.AudioDialogBase import (
    BPMEditorBase,
    AudioEditorBase,
    AudioLoadingDialog
)

from System.Interface.Windows.VersionPrankWindow import (
    VersionPrankWindow,
    should_show_version_prank
)

from System.Interface.Windows.QuitWindow               import QuitWindow
from System.Interface.Windows.ErrorWindow              import ErrorWindow
from System.Interface.Windows.SettingsWindow           import SettingsWindow
from System.Interface.Windows.DialogWindow             import DialogWindow
from System.Interface.Windows.DialogInputWindow        import DialogInputWindow
from System.Interface.Windows.TrimWarningDialog        import TrimWarningDialog
from System.Interface.Windows.ExportDialogWindow       import ExportDialogWindow
from System.Interface.Windows.AboutWindow              import AboutWindow
from System.Interface.Windows.WalterWindow             import WalterWindow
from System.Interface.Windows.ByteBeatWindow           import ByteBeatWindow
from System.Interface.Windows.TamashikaWindow          import ParryGameWindow
from System.Interface.Windows.HeartDodgeWindow         import HeartDodgeWindow
from System.Interface.Windows.AudioSetupDialog         import AudioSetupDialog
from System.Interface.Windows.ExistingAudioSetupDialog import ExistingAudioSetupDialog
from System.Interface.Windows.GlyphtoneEditor          import GlyphtoneEditor
from System.Interface.Windows.ImportWindow             import ImportWindow
from System.Interface.Windows.Playground               import Playground
from System.Interface.Windows.Tutorial                 import Tutorial
from System.Interface.Windows.GlyphVisualizer          import GlyphVisualizer
from System.Interface.Windows.FeedbackWindow           import FeedbackWindow
from System.Interface.Windows.GlyphCacheDebugWindow    import GlyphCacheDebugWindow
from System.Interface.Windows.DeviceStatusWindow       import DeviceStatusWindow

from System.Interface.Windows.SegmentEditor import (
    SegmentEditor,
    MatrixSegmentEditor,
    VideoGlyphEditor
)