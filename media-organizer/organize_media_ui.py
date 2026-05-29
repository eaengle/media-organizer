#!/usr/bin/env python3
"""
Tkinter UI for organize_media.py

Run with:
    python organize_media_ui.py
"""

import json
import queue
import shutil
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from organize_media import PILLOW_AVAILABLE, organize

_KEYRING_SERVICE = 'media-organizer-icloud'
_CONFIG_FILE = Path.home() / '.media_organizer.json'

# ---------------------------------------------------------------------------
# Colours / style constants
# ---------------------------------------------------------------------------
BG = '#1e1e2e'
PANEL = '#2a2a3d'
ACCENT = '#7c6af7'
ACCENT_HOVER = '#6a58e0'
FG = '#cdd6f4'
FG_DIM = '#6c7086'
GREEN = '#a6e3a1'
RED = '#f38ba8'
YELLOW = '#f9e2af'
FONT = ('Segoe UI', 10)
FONT_BOLD = ('Segoe UI', 10, 'bold')
MONO = ('Consolas', 9)


class HoverButton(tk.Button):
    def __init__(self, master, **kw):
        kw.setdefault('relief', 'flat')
        kw.setdefault('cursor', 'hand2')
        self._bg = kw.get('bg', ACCENT)
        self._hover_bg = kw.pop('hover_bg', ACCENT_HOVER)
        super().__init__(master, **kw)
        self.bind('<Enter>', lambda _: self.config(bg=self._hover_bg))
        self.bind('<Leave>', lambda _: self.config(bg=self._bg))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Media Organizer')
        self.resizable(True, True)
        self.minsize(640, 560)
        self.configure(bg=BG)

        # State
        self._icloud_api = None
        self._icloud_email = tk.StringVar()
        self._icloud_status = tk.StringVar(value='Not connected')
        self._dest = tk.StringVar()
        self._structure = tk.StringVar(value='year-month')
        self._action = tk.StringVar(value='copy')
        self._dup_action = tk.StringVar(value='move-to-folder')
        self._recursive = tk.BooleanVar(value=True)
        self._dry_run = tk.BooleanVar(value=False)
        self._batch_size = tk.IntVar(value=0)
        self._running = False
        self._log_queue: queue.Queue[str | None] = queue.Queue()

        self._build_ui()
        self._after_id: str | None = None
        self._load_settings()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

        if not PILLOW_AVAILABLE:
            self._log(
                'Warning: Pillow not installed — EXIF dates unavailable. '
                'Install with:  pip install Pillow\n',
                tag='warn',
            )

    # -----------------------------------------------------------------------
    # UI construction
    # -----------------------------------------------------------------------

    def _build_ui(self):
        pad = {'padx': 16, 'pady': 8}

        # ---- Sources ----
        src_frame = tk.LabelFrame(
            self, text='  Sources  ', bg=BG, fg=FG_DIM,
            font=FONT, bd=1, relief='groove',
        )
        src_frame.pack(fill='x', **pad)

        lb_row = tk.Frame(src_frame, bg=BG)
        lb_row.pack(fill='x', padx=8, pady=(4, 0))
        self._sources_lb = tk.Listbox(
            lb_row, bg=PANEL, fg=FG, font=FONT, height=3,
            selectbackground=ACCENT, selectforeground='white',
            relief='flat', bd=4, activestyle='none',
        )
        self._sources_lb.pack(side='left', fill='x', expand=True)
        sb = tk.Scrollbar(lb_row, command=self._sources_lb.yview, bg=PANEL)
        sb.pack(side='left', fill='y')
        self._sources_lb.config(yscrollcommand=sb.set)

        src_btn_row = tk.Frame(src_frame, bg=BG)
        src_btn_row.pack(fill='x', padx=8, pady=(4, 8))
        HoverButton(src_btn_row, text='Add Local…', bg=PANEL, hover_bg='#3a3a5c',
                    fg=FG, font=FONT, padx=8, pady=3,
                    command=self._add_local).pack(side='left', padx=(0, 6))
        HoverButton(src_btn_row, text='Remove', bg=PANEL, hover_bg='#3a3a5c',
                    fg=FG, font=FONT, padx=8, pady=3,
                    command=self._remove_source).pack(side='left')

        # ---- iCloud Photos ----
        ic_frame = tk.LabelFrame(
            self, text='  iCloud Photos  ', bg=BG, fg=FG_DIM,
            font=FONT, bd=1, relief='groove',
        )
        ic_frame.pack(fill='x', **pad)
        ic_frame.columnconfigure(1, weight=1)

        tk.Label(ic_frame, text='Apple ID:', bg=BG, fg=FG, font=FONT, anchor='e',
                 ).grid(row=0, column=0, sticky='e', padx=(8, 0), pady=4)
        tk.Entry(ic_frame, textvariable=self._icloud_email, bg=PANEL, fg=FG,
                 insertbackground=FG, relief='flat', font=FONT, bd=4,
                 ).grid(row=0, column=1, sticky='ew', padx=8, pady=4)

        tk.Label(ic_frame, text='Password:', bg=BG, fg=FG, font=FONT, anchor='e',
                 ).grid(row=1, column=0, sticky='e', padx=(8, 0), pady=4)
        self._icloud_pass = tk.Entry(ic_frame, show='●', bg=PANEL, fg=FG,
                                     insertbackground=FG, relief='flat', font=FONT, bd=4)
        self._icloud_pass.grid(row=1, column=1, sticky='ew', padx=8, pady=4)

        ic_bottom = tk.Frame(ic_frame, bg=BG)
        ic_bottom.grid(row=2, column=0, columnspan=2, sticky='w', padx=8, pady=(2, 8))
        self._connect_btn = HoverButton(
            ic_bottom, text='Connect', bg=PANEL, hover_bg='#3a3a5c',
            fg=FG, font=FONT, padx=10, pady=3, command=self._on_icloud_connect,
        )
        self._connect_btn.pack(side='left', padx=(0, 10))
        tk.Label(ic_bottom, textvariable=self._icloud_status,
                 bg=BG, fg=FG_DIM, font=FONT).pack(side='left')

        # ---- Destination ----
        dest_frame = tk.LabelFrame(
            self, text='  Destination  ', bg=BG, fg=FG_DIM,
            font=FONT, bd=1, relief='groove',
        )
        dest_frame.pack(fill='x', **pad)
        self._dir_row(dest_frame, 'Destination:', self._dest, self._browse_dest)

        # ---- Options ----
        opt_frame = tk.LabelFrame(
            self, text='  Options  ', bg=BG, fg=FG_DIM,
            font=FONT, bd=1, relief='groove',
        )
        opt_frame.pack(fill='x', **pad)
        opt_frame.columnconfigure(1, weight=1)

        self._label_row(opt_frame, 0, 'Folder structure:')
        struct_box = ttk.Combobox(
            opt_frame, textvariable=self._structure,
            values=['year', 'year-month', 'year-month-day'],
            state='readonly', width=22,
        )
        struct_box.grid(row=0, column=1, sticky='w', padx=8, pady=4)

        self._label_row(opt_frame, 1, 'Action:')
        action_frame = tk.Frame(opt_frame, bg=BG)
        action_frame.grid(row=1, column=1, sticky='w', padx=8, pady=4)
        for val, lbl in (('copy', 'Copy'), ('move', 'Move')):
            tk.Radiobutton(
                action_frame, text=lbl, variable=self._action, value=val,
                bg=BG, fg=FG, selectcolor=PANEL, activebackground=BG,
                activeforeground=FG, font=FONT,
            ).pack(side='left', padx=(0, 12))

        self._label_row(opt_frame, 2, 'Duplicates:')
        dup_box = ttk.Combobox(
            opt_frame, textvariable=self._dup_action,
            values=['move-to-folder', 'skip', 'delete'],
            state='readonly', width=22,
        )
        dup_box.grid(row=2, column=1, sticky='w', padx=8, pady=4)

        check_frame = tk.Frame(opt_frame, bg=BG)
        check_frame.grid(row=3, column=0, columnspan=2, sticky='w', padx=8, pady=(4, 4))
        for var, lbl in ((self._recursive, 'Recursive (scan subfolders)'),
                         (self._dry_run, 'Dry run (preview only)')):
            tk.Checkbutton(
                check_frame, text=lbl, variable=var,
                bg=BG, fg=FG, selectcolor=PANEL, activebackground=BG,
                activeforeground=FG, font=FONT,
            ).pack(side='left', padx=(0, 20))

        self._label_row(opt_frame, 4, 'Batch size:')
        batch_frame = tk.Frame(opt_frame, bg=BG)
        batch_frame.grid(row=4, column=1, sticky='w', padx=8, pady=(4, 8))
        tk.Spinbox(
            batch_frame, from_=0, to=99999, textvariable=self._batch_size,
            width=8, bg=PANEL, fg=FG, buttonbackground=PANEL,
            insertbackground=FG, relief='flat', font=FONT,
        ).pack(side='left')
        tk.Label(batch_frame, text='  (0 = all)', bg=BG, fg=FG_DIM, font=FONT,
                 ).pack(side='left')

        # Style comboboxes
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('TCombobox', fieldbackground=PANEL, background=PANEL,
                         foreground=FG, selectbackground=ACCENT,
                         selectforeground=FG, bordercolor=FG_DIM)

        # ---- Start button ----
        btn_frame = tk.Frame(self, bg=BG)
        btn_frame.pack(fill='x', padx=16, pady=(0, 8))

        self._start_btn = HoverButton(
            btn_frame, text='Start Organizing',
            bg=ACCENT, hover_bg=ACCENT_HOVER, fg='white',
            font=FONT_BOLD, padx=24, pady=8,
            command=self._on_start,
        )
        self._start_btn.pack(side='left')

        self._stop_btn = HoverButton(
            btn_frame, text='Stop',
            bg='#45475a', hover_bg='#585b70', fg=FG,
            font=FONT_BOLD, padx=24, pady=8,
            command=self._on_stop, state='disabled',
        )
        self._stop_btn.pack(side='left', padx=(8, 0))

        # ---- Log ----
        log_frame = tk.LabelFrame(
            self, text='  Log  ', bg=BG, fg=FG_DIM,
            font=FONT, bd=1, relief='groove',
        )
        log_frame.pack(fill='both', expand=True, padx=16, pady=(0, 8))

        self._log_text = scrolledtext.ScrolledText(
            log_frame, bg='#11111b', fg=FG, font=MONO,
            insertbackground=FG, wrap='word', state='disabled',
            relief='flat', bd=0,
        )
        self._log_text.pack(fill='both', expand=True, padx=4, pady=4)
        self._log_text.tag_config('warn', foreground=YELLOW)
        self._log_text.tag_config('error', foreground=RED)
        self._log_text.tag_config('dup', foreground=YELLOW)
        self._log_text.tag_config('ok', foreground=GREEN)
        self._log_text.tag_config('summary', foreground=ACCENT)
        self._log_text.tag_config('dim', foreground=FG_DIM)

        # ---- Progress bar ----
        self._progress = ttk.Progressbar(self, mode='indeterminate')
        self._progress.pack(fill='x', padx=16, pady=(0, 8))

        # ---- Status bar ----
        self._status_var = tk.StringVar(value='Ready')
        tk.Label(
            self, textvariable=self._status_var,
            bg=PANEL, fg=FG_DIM, font=FONT, anchor='w', padx=8,
        ).pack(fill='x', side='bottom')

    def _dir_row(self, parent, label, var, cmd):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill='x', padx=8, pady=4)
        tk.Label(row, text=label, bg=BG, fg=FG, font=FONT, width=12, anchor='w').pack(side='left')
        tk.Entry(
            row, textvariable=var, bg=PANEL, fg=FG, insertbackground=FG,
            relief='flat', font=FONT, bd=4,
        ).pack(side='left', fill='x', expand=True, padx=(0, 8))
        HoverButton(
            row, text='Browse…', bg=PANEL, hover_bg='#3a3a5c', fg=FG,
            font=FONT, padx=8, pady=3, command=cmd,
        ).pack(side='left')

    def _label_row(self, parent, row, text):
        tk.Label(
            parent, text=text, bg=BG, fg=FG, font=FONT, anchor='e',
        ).grid(row=row, column=0, sticky='e', padx=(8, 0), pady=4)

    # -----------------------------------------------------------------------
    # Source list callbacks
    # -----------------------------------------------------------------------

    def _add_local(self):
        d = filedialog.askdirectory(title='Select source folder')
        if d and d not in self._sources_lb.get(0, 'end'):
            self._sources_lb.insert('end', d)

    def _remove_source(self):
        sel = self._sources_lb.curselection()
        for i in reversed(sel):
            self._sources_lb.delete(i)

    def _browse_dest(self):
        d = filedialog.askdirectory(title='Select destination folder')
        if d:
            self._dest.set(d)

    # -----------------------------------------------------------------------
    # iCloud authentication
    # -----------------------------------------------------------------------

    def _load_settings(self):
        try:
            import keyring
            if not _CONFIG_FILE.exists():
                return
            data = json.loads(_CONFIG_FILE.read_text())
            if dest := data.get('dest'):
                self._dest.set(dest)
            for src in data.get('sources', []):
                self._sources_lb.insert('end', src)
            if v := data.get('structure'):
                self._structure.set(v)
            if v := data.get('action'):
                self._action.set(v)
            if v := data.get('dup_action'):
                self._dup_action.set(v)
            if 'recursive' in data:
                self._recursive.set(data['recursive'])
            if 'dry_run' in data:
                self._dry_run.set(data['dry_run'])
            if 'batch_size' in data:
                self._batch_size.set(data['batch_size'])
            if email := data.get('icloud_email'):
                self._icloud_email.set(email)
                password = keyring.get_password(_KEYRING_SERVICE, email)
                if password:
                    self._icloud_pass.delete(0, 'end')
                    self._icloud_pass.insert(0, password)
        except Exception:
            pass

    def _save_settings(self):
        try:
            import keyring
            email = self._icloud_email.get().strip()
            password = self._icloud_pass.get()
            data = {
                'dest': self._dest.get(),
                'sources': list(self._sources_lb.get(0, 'end')),
                'structure': self._structure.get(),
                'action': self._action.get(),
                'dup_action': self._dup_action.get(),
                'recursive': self._recursive.get(),
                'dry_run': self._dry_run.get(),
                'icloud_email': email,
                'batch_size': self._batch_size.get(),
            }
            _CONFIG_FILE.write_text(json.dumps(data))
            if email and password:
                keyring.set_password(_KEYRING_SERVICE, email, password)
        except Exception:
            pass

    def _on_close(self):
        self._save_settings()
        self.destroy()

    def _on_icloud_connect(self):
        email = self._icloud_email.get().strip()
        password = self._icloud_pass.get()
        if not email or not password:
            messagebox.showerror('Missing credentials', 'Enter Apple ID and password.')
            return
        self._icloud_status.set('Connecting…')
        self._connect_btn.config(state='disabled')
        threading.Thread(target=self._icloud_auth_worker, args=(email, password),
                         daemon=True).start()

    def _icloud_auth_worker(self, email: str, password: str):
        try:
            from pyicloud import PyiCloudService
            api = PyiCloudService(email, password)
            if api.requires_2fa:
                self.after(0, lambda: self._ask_2fa(api))
                return
            self._icloud_api = api
            self._save_settings()
            self.after(0, lambda: self._icloud_status.set(f'Connected as {email}'))
        except Exception as e:
            self.after(0, lambda err=e: self._icloud_status.set(f'Error: {err}'))
        finally:
            self.after(0, lambda: self._connect_btn.config(state='normal'))

    def _ask_2fa(self, api):
        code = simpledialog.askstring(
            'Two-Factor Authentication',
            'Enter the 6-digit code sent to your trusted device:',
            parent=self,
        )
        if not code:
            self._icloud_status.set('Not connected')
            self._connect_btn.config(state='normal')
            return
        threading.Thread(target=self._icloud_2fa_worker, args=(api, code.strip()),
                         daemon=True).start()

    def _icloud_2fa_worker(self, api, code: str):
        try:
            if not api.validate_2fa_code(code):
                self.after(0, lambda: self._icloud_status.set('Invalid 2FA code'))
                return
            if not api.is_trusted_session:
                api.trust_session()
            self._icloud_api = api
            email = self._icloud_email.get().strip()
            self._save_credentials(email, self._icloud_pass.get())
            self.after(0, lambda: self._icloud_status.set(f'Connected as {email}'))
        except Exception as e:
            self.after(0, lambda err=e: self._icloud_status.set(f'Error: {err}'))
        finally:
            self.after(0, lambda: self._connect_btn.config(state='normal'))

    # -----------------------------------------------------------------------
    # Start / stop
    # -----------------------------------------------------------------------

    def _on_start(self):
        source_strs = list(self._sources_lb.get(0, 'end'))
        dest_str = self._dest.get().strip()

        if not source_strs and self._icloud_api is None:
            messagebox.showerror('Missing input',
                                 'Add at least one local folder or connect to iCloud.')
            return
        if not dest_str:
            messagebox.showerror('Missing input', 'Please select a destination folder.')
            return

        sources = [Path(s) for s in source_strs]
        dest = Path(dest_str)

        bad = [s for s in sources if not s.is_dir()]
        if bad:
            messagebox.showerror('Invalid source', f'Not a directory:\n' + '\n'.join(str(b) for b in bad))
            return

        if self._dup_action.get() == 'delete' and not self._dry_run.get():
            if not messagebox.askyesno(
                'Confirm delete duplicates',
                'Duplicate files will be permanently deleted.\n\nContinue?',
            ):
                return

        self._clear_log()
        self._running = True
        self._start_btn.config(state='disabled')
        self._stop_btn.config(state='normal')
        self._progress.start(12)
        self._status_var.set('Running…')

        self._stop_event = threading.Event()

        thread = threading.Thread(
            target=self._worker,
            args=(sources, dest),
            daemon=True,
        )
        thread.start()
        self._poll_log()

    def _on_stop(self):
        if hasattr(self, '_stop_event'):
            self._stop_event.set()
        self._status_var.set('Stopping…')

    def _worker(self, sources: list[Path], dest: Path):
        """Runs in a background thread; captures stdout into the log queue."""
        old_stdout = sys.stdout
        sys.stdout = _QueueWriter(self._log_queue)
        temp_dir = None
        try:
            if self._dry_run.get():
                sys.stdout.write('DRY RUN — no files will be changed.\n\n')

            all_sources = list(sources)
            limit = self._batch_size.get() or None

            if self._icloud_api is not None:
                temp_dir = Path(tempfile.mkdtemp(prefix='icloud_'))
                # Get count from album metadata (single API call, not a full page scan)
                try:
                    total = len(self._icloud_api.photos.all)
                    sys.stdout.write(f'Found {total} photo(s) in iCloud.\n\n')
                    self.after(0, lambda t=total: self._begin_icloud_progress(t))
                except Exception:
                    total = None
                    sys.stdout.write('Scanning iCloud library…\n\n')
                for i, photo in enumerate(self._icloud_api.photos.all):
                    if self._stop_event.is_set():
                        break
                    if limit and i >= limit:
                        break
                    n = i + 1
                    if total is not None:
                        self.after(0, lambda n=n, t=total: self._update_icloud_progress(n, t))
                    else:
                        self.after(0, lambda n=n: self._status_var.set(f'Downloading iCloud: {n}…'))
                    target = temp_dir / photo.filename
                    label = f'{n}/{total}' if total else str(n)
                    sys.stdout.write(f'  [{label}] {photo.filename}\n')
                    if not target.exists() and not self._dry_run.get():
                        data = photo.download()
                        with open(target, 'wb') as f:
                            if isinstance(data, bytes):
                                f.write(data)
                            else:
                                for chunk in data.iter_content(chunk_size=65536):
                                    f.write(chunk)
                self.after(0, self._end_icloud_progress)
                if not self._stop_event.is_set():
                    all_sources.append(temp_dir)
                    sys.stdout.write('\nDownload complete.\n\n')

            if not self._stop_event.is_set():
                organize(
                    sources=all_sources,
                    dest=dest,
                    structure=self._structure.get(),
                    action=self._action.get(),
                    dup_action=self._dup_action.get(),
                    recursive=self._recursive.get(),
                    dry_run=self._dry_run.get(),
                    limit=limit,
                )
        except Exception as e:
            sys.stdout.write(f'\nERROR: {e}\n')
        finally:
            sys.stdout = old_stdout
            if temp_dir and temp_dir.exists():
                shutil.rmtree(str(temp_dir), ignore_errors=True)
            self._log_queue.put(None)   # sentinel

    def _poll_log(self):
        """Drain the queue into the log widget; reschedule until sentinel arrives."""
        try:
            while True:
                msg = self._log_queue.get_nowait()
                if msg is None:
                    self._on_done()
                    return
                self._log(msg)
        except queue.Empty:
            pass
        self._after_id = self.after(50, self._poll_log)

    def _begin_icloud_progress(self, total: int):
        self._progress.stop()
        self._progress.config(mode='determinate', maximum=total, value=0)

    def _update_icloud_progress(self, n: int, total: int):
        self._progress.config(value=n)
        self._status_var.set(f'Downloading iCloud: {n} / {total}')

    def _end_icloud_progress(self):
        self._progress.config(mode='indeterminate', value=0)
        self._progress.start(12)
        self._status_var.set('Organizing…')

    def _on_done(self):
        self._running = False
        self._start_btn.config(state='normal')
        self._stop_btn.config(state='disabled')
        self._progress.stop()
        self._status_var.set('Done')

    # -----------------------------------------------------------------------
    # Log helpers
    # -----------------------------------------------------------------------

    def _log(self, text: str, tag: str | None = None):
        self._log_text.config(state='normal')
        if tag:
            self._log_text.insert('end', text, tag)
        else:
            # Auto-colour based on content
            lower = text.lower()
            if 'duplicate' in lower:
                self._log_text.insert('end', text, 'dup')
            elif 'error' in lower:
                self._log_text.insert('end', text, 'error')
            elif lower.strip().startswith('copy') or lower.strip().startswith('move'):
                self._log_text.insert('end', text, 'ok')
            elif lower.strip().startswith('---'):
                self._log_text.insert('end', text, 'summary')
            elif lower.strip().startswith('found'):
                self._log_text.insert('end', text, 'dim')
            else:
                self._log_text.insert('end', text)
        self._log_text.see('end')
        self._log_text.config(state='disabled')

    def _clear_log(self):
        self._log_text.config(state='normal')
        self._log_text.delete('1.0', 'end')
        self._log_text.config(state='disabled')


# ---------------------------------------------------------------------------
# Helper: redirect sys.stdout to a queue
# ---------------------------------------------------------------------------

class _QueueWriter:
    def __init__(self, q: queue.Queue):
        self._q = q

    def write(self, text: str):
        if text:
            self._q.put(text)

    def flush(self):
        pass


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    app = App()
    app.mainloop()
