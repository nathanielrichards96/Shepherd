if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    import sys
    from pathlib import Path
    from zhcoach.logging_support import configure
    folder = Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]
    logger = configure(folder)
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--self-test':
            from zhcoach.diagnostics import run
            sys.exit(0 if run(sys.argv[2]) else 1)
        if sys.argv[1:2]==['--prepare-intro']:
            # Setup step: copy the greeting and portrait from the player's own C&C install (optional folder).
            from zhcoach.intro import extract_from_install,CACHE_NAME,PORTRAIT_CACHE
            extract_from_install(folder,sys.argv[2] if len(sys.argv)>2 else None)
            sys.exit(0 if (folder/CACHE_NAME).is_file() and (folder/PORTRAIT_CACHE).is_file() else 3)
        if sys.argv[1:]==['--warm-cache']:
            # Packaging step: prebuild the catalogue cache so a fresh install starts fast.
            from zhcoach.catalog_cache import load_validated_stats
            load_validated_stats(folder,write=True);sys.exit(0)
        from zhcoach.app import main
        main()
    except Exception as error:
        logger.critical('startup_failed',exc_info=True)
        # Never open a modal error dialog over a fullscreen competitive game.
        # Diagnostic launcher exposes stderr; normal startup preserves its log.
        if sys.stderr:print(f'{error}\nSee {folder / "logs/application.jsonl"}',file=sys.stderr)
        sys.exit(1)
