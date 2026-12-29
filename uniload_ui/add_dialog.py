"""Smart link inspection and format/quality selection dialog for UniLoad Pro v13.0."""

from __future__ import annotations

import logging
from typing import Final

from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.config import QUALITY_BEST, CoreConfig
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    EngineKind,
    MediaCategory,
    MediaFormat,
    ProbeResult,
    RequestContext,
)
from uniload_core.storage import AppPaths, get_category_root_dir
from uniload_ui.help_window import TOPIC_ADD, install_help_key
from uniload_ui.icons import icon, on_accent_icon
from uniload_ui.messages import force_plain_text_labels
from uniload_ui.theme import active_palette, apply_windows_frame, create_mono_font, scaled
from uniload_ui.widgets import (
    ChoiceBox,
    LinkEdit,
    announce,
    describe_button,
    fit_dialog,
    scroll_page,
)
from uniload_ui.workers import (
    DownloadRequest,
    InspectWorker,
    LoginSource,
    format_bytes,
    play_ui_sound,
)

logger = logging.getLogger(__name__)

# Labels are parsed for numbers (2160, 720, 320) and "wav": translations must keep them.
# None stands for "best" and is shown in the interface language.
_FALLBACK_VIDEO_QUALITIES: Final[tuple[str | None, ...]] = (
    None,
    "4K (Ultra HD)",
    "1080p (Full HD)",
    "720p",
    "480p",
)
_FALLBACK_AUDIO_QUALITIES: Final[tuple[str, ...]] = (
    "MP3 (320k)",
    "MP3 (192k)",
    "WAV (Lossless)",
)


def _category_destination_label(paths: AppPaths, category: MediaCategory, site_key: str) -> str:
    """Describe where a download will be saved, following the user's folder settings."""
    root = get_category_root_dir(paths, category)
    return str(root / site_key)


def expected_turbo_threads(config: CoreConfig, probe: ProbeResult) -> int:
    """Return how many threads the Turbo engine will really use (mirrors TurboEngine)."""
    total = probe.total_bytes
    if (
        probe.requires_single_thread
        or not probe.supports_ranges
        or total is None
        or total < config.min_split_size_bytes
        or config.threads <= 1
    ):
        return 1
    return min(config.threads, max(1, total // config.min_split_size_bytes))


def _format_option_text(fmt: MediaFormat) -> str:
    """Format a server MediaFormat option with size estimate when available."""
    size_bytes = fmt.filesize_bytes or fmt.filesize_approx_bytes
    if size_bytes and size_bytes > 0:
        return f"{fmt.label} — ~{format_bytes(size_bytes)}"
    return fmt.label


class AddDownloadDialog(QDialog):
    """Modal dialog that probes a link via LinkInspector and offers server-specific choices."""

    def __init__(
        self,
        manager: DownloadManager,
        *,
        initial_url: str = "",
        auto_inspect: bool = False,
        probe: ProbeResult | None = None,
        context: RequestContext | None = None,
        login: LoginSource | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._worker: InspectWorker | None = None
        self._probe: ProbeResult | None = None
        self._result_request: DownloadRequest | None = None
        self._inspect_seq = 0
        # The exact text the current check or its result belongs to
        self._inspected_url: str | None = None
        # Referer and title belong to the link that the browser found, not to another one
        self._context = context
        self._login = login
        self._context_url = initial_url.strip()

        self.setWindowTitle(tr("add.window_title"))
        self.setModal(True)

        self._build_ui()
        fit_dialog(self, 620, 300)
        # Titles, file names and errors come from remote servers: never render them as HTML
        force_plain_text_labels(self)
        install_help_key(self, TOPIC_ADD)
        apply_windows_frame(self)

        seed_url = initial_url.strip()
        if not seed_url:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clip_text = clipboard.text().strip()
                if clip_text.lower().startswith(("http://", "https://")):
                    seed_url = clip_text

        if seed_url:
            self.url_input.setText(seed_url)
            self.btn_start.setEnabled(True)
            if probe is not None:
                self._inspected_url = seed_url
                self._on_probe_ready(self._inspect_seq, probe)
            elif auto_inspect:
                QTimer.singleShot(50, self.start_inspection)

    @property
    def download_request(self) -> DownloadRequest | None:
        """Return the confirmed DownloadRequest after dialog acceptance."""
        return self._result_request

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(14)
        self._page = QWidget()
        root = QVBoxLayout(self._page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        title = QLabel(tr("add.title"))
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        subtitle = QLabel(tr("add.subtitle"))
        subtitle.setObjectName("MutedText")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # URL input row with accessible buddy label
        url_label = QLabel(tr("add.url_label"))
        root.addWidget(url_label)

        url_row = QHBoxLayout()
        url_row.setSpacing(10)

        self.url_input = LinkEdit()
        self.url_input.setPlaceholderText("https://...")
        self.url_input.setAccessibleName(tr("add.url_accessible"))
        self.url_input.textChanged.connect(self._on_url_changed)
        self.url_input.returnPressed.connect(self.start_inspection)
        url_label.setBuddy(self.url_input)
        url_row.addWidget(self.url_input, 1)

        self.btn_inspect = QPushButton(tr("add.inspect"))
        describe_button(self.btn_inspect, tr("add.inspect_accessible"))
        self.btn_inspect.clicked.connect(self.start_inspection)
        url_row.addWidget(self.btn_inspect)
        root.addLayout(url_row)

        # Inspection status & indeterminate progress indicator
        self.probe_progress = QProgressBar()
        self.probe_progress.setRange(0, 0)
        self.probe_progress.setTextVisible(False)
        self.probe_progress.setMaximumHeight(6)
        self.probe_progress.setVisible(False)
        root.addWidget(self.probe_progress)

        self.status_row = QHBoxLayout()
        self.status_row.setSpacing(10)
        self.badge_engine = QLabel(tr("add.badge_ready"))
        self.badge_engine.setObjectName("BadgeBlue")
        self.status_row.addWidget(self.badge_engine)

        self.lbl_probe_status = QLabel(tr("add.press_inspect"))
        self.lbl_probe_status.setObjectName("MutedText")
        self.lbl_probe_status.setWordWrap(True)
        self.status_row.addWidget(self.lbl_probe_status, 1)
        root.addLayout(self.status_row)

        # Inspection passport card
        self.info_card = QFrame()
        self.info_card.setObjectName("CardSurface")
        card_layout = QVBoxLayout(self.info_card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(8)

        self.lbl_name = QLabel(tr("add.name", name="—"))
        self.lbl_name.setObjectName("SectionHeading")
        self.lbl_name.setWordWrap(True)
        card_layout.addWidget(self.lbl_name)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(18)
        self.lbl_size = QLabel(tr("add.size", size="—"))
        self.lbl_size.setFont(create_mono_font(10))
        self.lbl_folder = QLabel(tr("add.folder", folder="—"))
        self.lbl_folder.setObjectName("MutedText")
        self.lbl_folder.setWordWrap(True)
        meta_row.addWidget(self.lbl_size)
        meta_row.addWidget(self.lbl_folder, 1)
        card_layout.addLayout(meta_row)

        self.lbl_integrity = QLabel(tr("add.mode_pending"))
        self.lbl_integrity.setObjectName("MutedText")
        self.lbl_integrity.setWordWrap(True)
        card_layout.addWidget(self.lbl_integrity)

        self.info_card.setVisible(False)
        root.addWidget(self.info_card)

        # Media options block (shown only for video/audio platforms)
        self.media_box = QFrame()
        self.media_box.setObjectName("CardSurface")
        media_layout = QVBoxLayout(self.media_box)
        media_layout.setContentsMargins(16, 14, 16, 14)
        media_layout.setSpacing(10)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(16)
        mode_label = QLabel(tr("add.type"))
        mode_row.addWidget(mode_label)

        self.radio_video = QRadioButton(tr("add.video"))
        self.radio_video.setChecked(True)
        self.radio_audio = QRadioButton(tr("add.audio"))
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.radio_video)
        self.mode_group.addButton(self.radio_audio)
        self.radio_video.toggled.connect(self._refresh_media_format_combo)

        mode_row.addWidget(self.radio_video)
        mode_row.addWidget(self.radio_audio)
        mode_row.addStretch(1)
        media_layout.addLayout(mode_row)

        quality_row = QHBoxLayout()
        quality_row.setSpacing(12)
        quality_label = QLabel(tr("add.quality"))
        self.combo_format = ChoiceBox()
        self.combo_format.setAccessibleName(tr("add.quality_accessible"))
        quality_label.setBuddy(self.combo_format)
        quality_row.addWidget(quality_label)
        quality_row.addWidget(self.combo_format, 1)
        media_layout.addLayout(quality_row)

        self.media_box.setVisible(False)
        root.addWidget(self.media_box)
        root.addStretch(1)
        self._scroll = scroll_page(self._page)
        outer.addWidget(self._scroll, 1)

        # Action footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch(1)

        self.btn_start = QPushButton(tr("add.start"))
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.setEnabled(False)
        self.btn_start.setDefault(True)
        self.btn_start.clicked.connect(self._accept_download)
        footer.addWidget(self.btn_start)

        # The same order as in Settings: the action first, then Cancel
        self.btn_cancel = QPushButton(tr("settings.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        outer.addLayout(footer)

        text_color = active_palette().text_primary
        self.btn_inspect.setIcon(icon("search", text_color))
        self.btn_start.setIcon(on_accent_icon("download"))
        self.radio_video.setIcon(icon("film", text_color))
        self.radio_audio.setIcon(icon("headphones", text_color))
        size = QSize(scaled(16), scaled(16))
        for button in (self.btn_inspect, self.btn_start, self.radio_video, self.radio_audio):
            button.setIconSize(size)

        # Explicit logical keyboard navigation order for NVDA
        self.setTabOrder(self.url_input, self.btn_inspect)
        self.setTabOrder(self.btn_inspect, self.radio_video)
        self.setTabOrder(self.radio_video, self.radio_audio)
        self.setTabOrder(self.radio_audio, self.combo_format)
        self.setTabOrder(self.combo_format, self.btn_start)
        self.setTabOrder(self.btn_start, self.btn_cancel)

    def _set_badge(self, text: str, style_id: str) -> None:
        self.badge_engine.setText(text)
        self.badge_engine.setObjectName(style_id)
        style = self.badge_engine.style()
        if style is not None:
            style.unpolish(self.badge_engine)
            style.polish(self.badge_engine)

    def _on_url_changed(self, text: str) -> None:
        self.btn_start.setEnabled(bool(text.strip()))
        if self._inspected_url is not None and text.strip() != self._inspected_url:
            self._forget_inspection()

    def _forget_inspection(self) -> None:
        """Drop the check of the previous link: its name and formats do not fit a new one."""
        self._detach_active_worker()
        self._inspect_seq += 1  # A late answer about the previous link is ignored
        self._inspected_url = None
        self._probe = None
        self.combo_format.clear()
        self.probe_progress.setVisible(False)
        self.info_card.setVisible(False)
        self.media_box.setVisible(False)
        self.btn_inspect.setEnabled(True)
        self._set_badge(tr("add.badge_ready"), "BadgeBlue")
        self.lbl_probe_status.setText(tr("add.press_inspect"))

    def _grow_to_content(self) -> None:
        """Make room for the result, up to the screen height; beyond that the page scrolls."""
        layout = self._page.layout()
        screen = self.screen()
        if layout is None or screen is None:
            return
        outer = self.layout()
        if outer is not None:
            outer.activate()  # The dialog may not have been shown yet
        layout.activate()
        needed = max(layout.heightForWidth(self._scroll.viewport().width()), 0)
        chrome = self.height() - self._scroll.viewport().height()
        limit = int(screen.availableGeometry().height() * 0.9)
        self.resize(self.width(), max(self.height(), min(needed + chrome, limit)))

    def start_inspection(self) -> None:
        """Start asynchronous LinkInspector probe for the entered URL."""
        raw_url = self.url_input.text().strip()
        if not raw_url:
            self.lbl_probe_status.setText(tr("add.enter_url"))
            self.url_input.setFocus()
            return

        self._detach_active_worker()
        self._inspect_seq += 1
        current_seq = self._inspect_seq
        self._probe = None
        self._inspected_url = raw_url

        self.probe_progress.setVisible(True)
        self.btn_inspect.setEnabled(False)
        self._set_badge(tr("add.badge_inspecting"), "BadgeViolet")
        self.lbl_probe_status.setText(tr("add.contacting"))

        mode = "audio" if self.radio_audio.isChecked() else "video"
        worker = InspectWorker(
            self._manager,
            raw_url,
            requested_mode=mode,
            context=self._context_for(raw_url),
            login=self._login,
        )

        def _handle_ready(res: object) -> None:
            self._on_probe_ready(current_seq, res)

        def _handle_failed(err: str) -> None:
            self._on_probe_failed(current_seq, err)

        worker.probe_ready.connect(_handle_ready)
        worker.probe_failed.connect(_handle_failed)
        self._worker = worker
        worker.start()

    def _on_probe_ready(self, seq: int, result_obj: object) -> None:
        if seq != self._inspect_seq or not isinstance(result_obj, ProbeResult):
            return

        self._probe = result_obj
        self.probe_progress.setVisible(False)
        self.btn_inspect.setEnabled(True)
        self.btn_start.setEnabled(True)
        self.info_card.setVisible(True)
        play_ui_sound("probe")

        display_name = result_obj.title or result_obj.filename
        if result_obj.is_playlist and result_obj.playlist_count:
            display_name = tr(
                "add.playlist", name=display_name, count=result_obj.playlist_count
            )
        self.lbl_name.setText(display_name)
        self.lbl_folder.setText(
            tr(
                "add.folder",
                folder=_category_destination_label(
                    self._manager.paths, result_obj.category, result_obj.site_key
                ),
            )
        )

        if result_obj.engine == EngineKind.MEDIA:
            self._set_badge(tr("add.badge_media"), "BadgeViolet")
            self.lbl_probe_status.setText(tr("add.media_recognized"))
            self.lbl_size.setText(tr("add.size", size=tr("add.size_depends")))
            self.lbl_integrity.setText(tr("add.media_engine_note"))
            if result_obj.category == MediaCategory.AUDIO:
                self.radio_audio.setChecked(True)
            else:
                self.radio_video.setChecked(True)
            self._refresh_media_format_combo()
            self.media_box.setVisible(True)
            self.combo_format.setFocus()
        else:
            self.media_box.setVisible(False)
            self.lbl_size.setText(tr("add.size", size=format_bytes(result_obj.total_bytes)))

            threads = expected_turbo_threads(self._manager.config, result_obj)
            if threads <= 1:
                self._set_badge(tr("add.badge_single"), "BadgeAmber")
                mode_note = tr("add.mode_single")
            else:
                self._set_badge(tr("add.badge_turbo", threads=threads), "BadgeEmerald")
                mode_note = tr("add.mode_turbo", threads=threads)

            checksum_note = (
                tr("add.server_hash", algo=result_obj.server_checksum_algo.upper())
                if result_obj.server_checksum_algo
                else tr("add.auto_sha")
            )
            self.lbl_integrity.setText(f"{mode_note}{checksum_note}")
            self.lbl_probe_status.setText(tr("add.file_ready"))
            self.btn_start.setFocus()
        self._grow_to_content()
        announce(self, f"{self.lbl_probe_status.text()} {display_name}")

    def _on_probe_failed(self, seq: int, error_msg: str) -> None:
        if seq != self._inspect_seq:
            return
        self.probe_progress.setVisible(False)
        self.btn_inspect.setEnabled(True)
        self._set_badge(tr("add.badge_failed"), "BadgeCrimson")
        self.lbl_probe_status.setText(error_msg)
        self.info_card.setVisible(False)
        self.media_box.setVisible(False)
        self.combo_format.clear()
        self._grow_to_content()
        play_ui_sound("error")
        announce(self, error_msg)

    def _refresh_media_format_combo(self) -> None:
        """Populate quality selector with actual formats from server or safe presets."""
        self.combo_format.clear()
        is_audio = self.radio_audio.isChecked()

        if self._probe is not None and self._probe.engine == EngineKind.MEDIA:
            target_cat = MediaCategory.AUDIO if is_audio else MediaCategory.VIDEO
            self.lbl_folder.setText(
                tr(
                    "add.folder",
                    folder=_category_destination_label(
                        self._manager.paths, target_cat, self._probe.site_key
                    ),
                )
            )
            # Whatever the site has, the sound is saved as MP3 or WAV
            videos = [
                fmt for fmt in self._probe.formats if fmt.category is MediaCategory.VIDEO
            ]
            if videos and not is_audio:
                self.combo_format.addItem(tr("add.best_auto"), None)
                for fmt in videos:
                    self.combo_format.addItem(_format_option_text(fmt), fmt.format_id)
                return

        presets = _FALLBACK_AUDIO_QUALITIES if is_audio else _FALLBACK_VIDEO_QUALITIES
        for label in presets:
            self.combo_format.addItem(label if label is not None else tr("add.quality.best"), None)

    def _accept_download(self) -> None:
        raw_url = self.url_input.text().strip()
        if not raw_url:
            return

        mode = "audio" if self.radio_audio.isChecked() else "video"
        selected_id_raw = self.combo_format.currentData()
        selected_id = str(selected_id_raw) if isinstance(selected_id_raw, str) else None
        quality_label = self.combo_format.currentText() or QUALITY_BEST

        self._result_request = DownloadRequest(
            url=raw_url,
            requested_mode=mode,
            quality_label=quality_label,
            selected_format_id=selected_id,
            probe=self._probe,
            context=self._context_for(raw_url),
        )
        self._detach_active_worker()
        self.accept()

    def _context_for(self, url: str) -> RequestContext | None:
        return self._context if url == self._context_url else None

    def _detach_active_worker(self) -> None:
        """Let a running probe end by itself; its answer is no longer needed."""
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()

    def reject(self) -> None:
        """Ensure background probe worker is safely detached on Escape or Cancel."""
        self._detach_active_worker()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Ensure background probe worker is safely detached when dialog closes."""
        self._detach_active_worker()
        super().closeEvent(event)
