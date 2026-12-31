# PyInstaller spec — Windows: build_exe.bat
block_cipher = None
a = Analysis(['muse_cut/__main__.py'], pathex=['.'], binaries=[], datas=[],
             hiddenimports=['muse_cut.gui.main_window','muse_cut.core.export'],
             hookspath=[], runtime_hooks=[], excludes=['faster_whisper'],
             cipher=block_cipher, noarchive=False)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='MuseCut',
          debug=False, strip=False, upx=True, console=False)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=True, name='MuseCut')
