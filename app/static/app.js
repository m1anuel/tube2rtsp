/* tube2rtsp WebUI */
(() => {
  'use strict';

  const I18N = {
    de: {
      doc_title: 'tube2rtsp – Web-Videos als RTSP-Kanal',
      format_label: 'Format',
      brand_sub: 'Web-Videos als RTSP-Kanal für dein Homelab',
      nav_logs: 'Logs',
      btn_next_video_tip: 'Nächstes Video',
      btn_repeat_tip: 'Wiederholen',
      btn_player_tip: 'Player öffnen',
      mix_eyebrow: 'Mix-Kanal',
      mix_title: 'Ein Stream, alle Seiten',
      mix_waiting: 'wartet …',
      copy_url: 'URL kopieren',
      mix_now: 'Läuft gerade',
      mix_rotation: 'Rotation',
      mix_next: 'Nächstes',
      mix_playlist: 'Playlist',
      mix_seek_title: 'Klicken, ziehen oder Pfeiltasten zum Spulen',
      pl_play_title: 'Dieses Video als Nächstes abspielen',
      toast_play_selected: 'Spiele „{title}“ als Nächstes.',
      pl_skip_title: 'Überspringen und als gespielt merken',
      toast_skip: 'Übersprungen: {title}',
      mix_up_next: 'Danach',
      rotation_state_order: 'Nacheinander',
      rotation_state_random: 'Gemischt (Zufall)',
      rotation_state_locked: 'Nur {site}',
      rotation_pick_hint: 'Seite auswählen, um nur von ihr zu streamen. Erneut klicken hebt die Auswahl auf.',
      rotation_unlock_hint: 'Nur noch {site} – erneut auf die Seite klicken zum Aufheben.',
      rotation_click_lock: 'Nur noch von {site} streamen',
      rotation_click_release: '{site} auswählen aufheben',
      toast_lock_site: 'Stream ab jetzt nur von {site}.',
      toast_unlock_site: 'Seitenrotation wieder aktiv.',
      hint_passthrough: 'Pass-through: Video wird nicht neu kodiert, Ton auf einheitliche Lautheit normalisiert (AAC).',
      sites_title: 'Seiten',
      sites_sub_order: 'Reihenfolge = Rotation im Mix: Die Seiten laufen nacheinander. Jede aktive Seite bekommt zusätzlich einen eigenen On-Demand-Stream (startet bei RTSP-Zugriff).',
      sites_sub_random: 'Zufall = gemischte Rotation im Mix: Die Seiten werden zufällig gewechselt. Jede aktive Seite bekommt zusätzlich einen eigenen On-Demand-Stream (startet bei RTSP-Zugriff).',
      sites_sub_locked: 'Nur {site} = Im Mix laufen nur Videos dieser Seite. Jede aktive Seite bekommt zusätzlich einen eigenen On-Demand-Stream (startet bei RTSP-Zugriff).',
      btn_add_site: '+ Seite hinzufügen',
      sites_collapse: 'Einklappen',
      sites_expand: 'Ausklappen',
      logs_collapse: 'Einklappen',
      logs_expand: 'Ausklappen',
      settings_collapse: 'Einklappen',
      settings_expand: 'Ausklappen',
      sites_loading: 'Lade Seiten …',
      settings_eyebrow: 'Einstellungen',
      settings_title: 'Wiedergabe & Auswahl',
      set_quality_label: 'Videoqualität',
      set_quality_help: 'Auflösung und Qualität der Quellen. „Best“ = höchste verfügbare Qualität.',
      set_refresh_label: 'Listen neu laden',
      set_refresh_help: 'Alle X Minuten werden die Listen neu geladen; die Auswahl beginnt wieder oben.',
      set_history_label: 'Verlauf: Gespieltes überspringen',
      set_history_help: 'So viele bereits gespielte Videos werden pro Seite übersprungen, bevor wiederholt wird.',
      set_max_videos_label: 'Max. Videos pro Seite (Top N)',
      set_max_videos_help: 'Nur die ersten N der Sortierung verwenden und darin bleiben. 0 = unbegrenzt.',
      set_min_label: 'Mindestdauer',
      set_min_help: 'Kürzere Videos überspringen. 0 = aus.',
      set_max_label: 'Maximaldauer',
      set_max_help: 'Längere Videos überspringen. 0 = aus.',
      set_videos_before_switch_label: 'Videos vor Seitenwechsel',
      set_videos_before_switch_help: 'So viele Videos laufen pro Seite, bevor der Mix zur nächsten Seite wechselt.',
      set_audio_sync_label: 'Tonversatz',
      set_audio_sync_help: 'Positiv = Ton später, negativ = Ton früher. 0 = synchron.',
      set_loudness_label: 'Tonpegel (relativ zu YouTube)',
      set_loudness_help: 'Alle Videos werden auf gleiche Lautheit normalisiert.',
      set_preload_label: 'Videos vorladen',
      set_preload_help: 'So viele kommende Videos werden im Hintergrund geholt und vorbereitet. 0 = aus.',
      set_download_limit_label: 'Download-Geschwindigkeit max.',
      set_download_limit_help: 'Limit für alle Downloads in Mbit/s. 0 = unbegrenzt.',
      set_rotation_label: 'Seitenrotation',
      set_rotation_order: 'Reihenfolge',
      set_rotation_random: 'Zufall',
      set_rotation_help: 'Reihenfolge: Seiten nacheinander wie in der Liste. Zufall: Nach jedem Seitenwechsel wird zufällig eine andere aktive Seite gewählt.',
      set_rotation_order_tip: 'Seitenrotation: Reihenfolge (der Liste folgen)',
      set_rotation_random_tip: 'Seitenrotation: Zufall (jede andere aktive Seite zufällig)',
      set_ondemand_label: 'On-Demand-Nachlauf',
      set_ondemand_help: 'Minuten ohne Zuschauer, bevor On-Demand-Streams stoppen (Mix bei On-Demand + Seitenkanäle).',
      chk_mix_ondemand: 'Mix-Kanal On-Demand (startet bei Zugriff, stoppt ohne Zuschauer)',
      chk_reencode: 'Codec-Fallback auf H.264',
      chk_reencode_help: 'Wandelt unbekannte Video-Codecs notfalls zu H.264 um.',
      chk_short_gop: 'Short-GOP für HLS (kurze Keyframes)',
      chk_short_gop_help: 'Kodiert Videos mit langen Keyframe-Abständen beim Vorladen auf H.264 mit Keyframes alle 2 s neu. Mehr CPU-Last, dafür kürzere HLS-Segmente und stabilere Latenz.',
      chk_hls_lowlatency: 'LL-HLS (Low-Latency, experimentell)',
      chk_hls_lowlatency_help: 'Kürzere HLS-Teile für geringere Latenz; nicht jeder TV-Player unterstützt LL-HLS. Wird nach Container-Neustart aktiv.',
      settings_group_playlist: 'Playlist & Auswahl',
      settings_group_preload: 'Vorladen & Netzwerk',
      settings_group_playback: 'Wiedergabe & Mix',
      rtsp_port_pre: 'Der RTSP-Port (',
      rtsp_port_post: ') wird im Container/Template festgelegt.',
      btn_save_settings: 'Einstellungen speichern',
      btn_clear_history: 'Gespielte vergessen',
      toast_history_cleared: 'Verlauf geleert – alle Seiten beginnen wieder oben in der Sortierung.',
      logs_eyebrow: 'Diagnose',
      logs_title: 'Logs',
      log_level_title: 'Mindest-Level',
      btn_logs_refresh: 'Aktualisieren',
      logs_loading: 'Lade Logs …',
      footer_note: 'Nur für Quellen nutzen, deren Nutzung/Weitergabe im eigenen Netzwerk erlaubt ist.',
      modal_page: 'Seite',
      modal_close: 'Schließen',
      modal_test: 'Testen',
      modal_cancel: 'Abbrechen',
      modal_save: 'Speichern',
      api_connect_failed: 'Keine Verbindung zur App: ',
      copy_not_possible: 'Kopieren nicht möglich',
      copy_ok: 'In die Zwischenablage kopiert.',
      copy_fail: 'Kopieren fehlgeschlagen: ',
      conn_lost: 'Verbindung verloren',
      prefetch_preparing: 'Wird vorbereitet …',
      prefetch_loading: 'Lädt …',
      mix_pill_stopped: 'gestoppt',
      mix_pill_playing: 'läuft',
      mix_pill_starting: 'startet …',
      mix_pill_paused: 'pausiert',
      mix_pill_error: 'Fehler',
      mix_pill_disabled: 'deaktiviert',
      mix_pill_idle: 'On-Demand · bereit',
      mode_ondemand: 'On-Demand',
      mode_live: 'Live',
      mode_toggle_aria: 'Betriebsmodus (On-Demand / Live)',
      toast_mode_saved: 'Modus: {mode}',
      mix_pill_wait_publisher: 'wartet auf Publisher',
      viewers_one: '1 Zuschauer',
      viewers_many: '{n} Zuschauer',
      viewers_clients_title: 'Streamt von: {clients}',
      meta_source: 'Quelle: {label}',
      mix_prefetch_next: 'Nächstes wird vorbereitet: ',
      mix_err_title: 'Stream-Fehler',
      mix_err_unknown: 'Unbekannter Fehler',
      mix_disabled_title: 'Mix-Kanal ist deaktiviert',
      mix_disabled_detail: 'In den Einstellungen „Mix-Kanal aktiv“ einschalten.',
      mix_idle_title: 'Mix-Kanal ist im On-Demand-Modus',
      mix_idle_detail: 'Startet automatisch bei RTSP-/HLS-Zugriff und stoppt nach {n} Minuten ohne Zuschauer.',
      mix_idle_cycle: 'Wird beim Start des Mix-Kanals aufgebaut.',
      mix_stopped_title: 'Mix-Kanal ist gestoppt',
      mix_stopped_detail: 'Wird automatisch neu gestartet …',
      mix_manual_stopped_detail: 'Gestoppt – Play startet die Wiedergabe.',
      mix_loading_next: 'Lade nächstes Video …',
      mix_starting: 'Starte Stream …',
      cycle_no_sites: 'Keine Seiten angelegt.',
      cycle_no_active: 'Keine aktive Seite – im Mix werden nur aktivierte Seiten verwendet.',
      cycle_chip_current: 'Aktuelle Seite',
      cycle_chip_switch: 'Zu „{name}“ wechseln – Stream bleibt verbunden, Seite wird vorgeladen',
      toast_switch_site: 'Wechsle zu „{name}“ – Stream bleibt verbunden.',
      cycle_page: 'Seite {idx}/{total}: {name} · {v}/{limit} Videos',
      cycle_switch_after: ' · Wechsel nach diesem Video',
      cycle_random: ' · Zufall',
      rotation_mode_saved: 'Seitenrotation: {mode}',
      pending_ready: 'Bereit zum Abspielen',
      pending_phase_waiting: 'Wartet',
      pending_phase_loading: 'Lädt …',
      pending_phase_processing: 'Wird bearbeitet …',
      pending_loading: '(lädt{pct})',
      pending_preparing: 'wird vorbereitet{pct}: {site}{title}',
      confirm_delete: 'Seite „{name}“ wirklich löschen? Der eigene RTSP-Kanal wird entfernt.',
      toast_site_deleted: 'Seite „{name}“ gelöscht.',
      toast_list_reloaded: 'Liste von „{name}“ wird neu geladen.',
      toast_stream_stopped: 'Stream „{name}“ gestoppt.',
      toast_skip_site: 'Nächstes Video – Stream „{name}“ startet neu, Zuschauer ggf. neu verbinden.',
      toast_site_enabled: 'Seite aktiviert.',
      toast_site_disabled: 'Seite deaktiviert.',
      toast_sort_saved: 'Sortierung gespeichert – Liste wird neu geladen.',
      toast_count_saved: 'Anzahl gespeichert.',
      card_active_title: 'Aktiv – im Mix und eigener Kanal',
      card_disabled_title: 'Deaktiviert',
      card_enabled_aria: 'Aktiv',
      card_move_up: 'Nach oben',
      card_move_down: 'Nach unten',
      card_sort_label: 'Sortierung',
      card_count_label: 'Videos vor Seitenwechsel',
      card_count_title: 'So viele Videos dieser Seite laufen im Mix, bevor zur nächsten Seite gewechselt wird.',
      card_copy: 'Kopieren',
      card_test: 'Testen',
      card_refresh: 'Liste neu laden',
      card_refresh_title: 'Liste dieser Seite neu laden (Verlauf bleibt erhalten)',
      card_skip: '⏭ Nächstes Video',
      card_skip_title: 'Aktuelles Video überspringen – dieser Stream startet neu, Zuschauer ggf. neu verbinden',
      card_stop: 'Stream stoppen',
      card_edit: 'Bearbeiten',
      card_delete: 'Löschen',
      adapter_note: 'Sortierungen und Video-Erkennung sind eingebaut; die Basis-URL ist i. d. R. unverändert.',
      empty_sites_title: 'Noch keine Seiten',
      empty_sites_text: 'Lege eine Seite an – als eigene HTML-Seite, per yt-dlp oder über einen eingebauten Adapter.',
      stream_disabled: 'deaktiviert',
      stream_idle: 'On-Demand – startet, sobald ein Client verbindet',
      stream_starting: 'startet …',
      stream_running_viewers: 'läuft · {readers}',
      stream_running_no_viewers: 'läuft · keine Zuschauer',
      stream_error: 'Fehler: {msg}',
      stream_unknown: 'unbekannt',
      stream_stopped: 'gestoppt',
      site_no_active: 'Kein aktives Video',
      site_disabled: 'Deaktiviert',
      site_waiting_next: 'Warte auf nächstes Video …',
      site_no_viewers: 'Kein Zuschauer verbunden',
      parts_history: 'Verlauf: {n}',
      parts_list_page: 'Liste: Seite {n}',
      parts_queued: '{n} vorgemerkt',
      parts_failed: 'Fehler: {n}',
      parts_list_loaded: 'Liste geladen vor {n}s',
      parts_preload: 'Vorrat: {n} bereit',
      parts_preload_loading: ', lädt{pct}',
      settings_saved: 'Einstellungen gespeichert.',
      logs_empty: 'Keine Logzeilen.',
      logs_failed: 'Logs konnten nicht geladen werden: ',
      test_title: 'Test: {name}',
      test_testing: 'Teste …',
      test_running_badge: 'Test läuft …',
      test_success: 'Test erfolgreich',
      test_failed: 'Test fehlgeschlagen',
      test_list_ok: 'Liste ok, Video-URL fehlgeschlagen',
      test_page_count: '{n} Videos auf Seite 1',
      video_url: 'Video-URL: {msg}',
      first_video_url: 'Erste Video-URL ({label})',
      standard: 'Standard',
      impersonation_on: ' · Impersonation an',
      quality_best: 'Beste verfügbare Qualität',
      quality_1080: 'Max. 1080p',
      quality_720: 'Max. 720p',
      quality_480: 'Niedrig (≤480p / SD)',
      form_template: 'Vorlage',
      form_template_help: 'Vorlage wählt eine Startkonfiguration – danach ist alles frei anpassbar.',
      form_custom_config: 'Eigene Konfiguration (nicht ändern)',
      form_sorts_title: 'Sortierungen & Listen-URLs',
      form_sorts_help: 'Platzhalter: {base} = Basis-URL, {page} = Seitennummer (ab 2). „Erste Seite“ optional, falls Seite 1 eine andere URL hat.',
      btn_add_sort: '+ Sortierung',
      form_items_title: 'Video-Elemente auf der Listenseite (CSS)',
      field_item_selector: 'Video-Element *',
      field_link_selector: 'Link darin',
      field_link_attr: 'Link-Attribut',
      field_title_selector: 'Titel (optional)',
      field_duration_selector: 'Dauer (optional)',
      form_resolve_title: 'Video-URL auflösen',
      form_resolve_help: 'Auf der Videoseite: per Regex-Muster (schnell, Standard) oder über yt-dlp.',
      radio_regex: 'Regex-Muster auf der Videoseite',
      radio_ytdlp: 'yt-dlp verwenden',
      form_patterns_help: 'Muster werden von oben nach unten probiert; je nach Videoqualität werden Hoch-/Niedrig-Muster bevorzugt.',
      btn_add_pattern: '+ Muster',
      form_patterns_empty: 'Noch keine Muster – „+ Muster“ hinzufügen.',
      pattern_label_ph: 'Bezeichnung (z. B. High MP4)',
      pattern_regex_ph: 'Regex mit Capture-Gruppe für die Video-URL, z. B. <source[^>]+src="([^"]+)">',
      quality_high: 'Qualität: Hoch',
      quality_low: 'Qualität: Niedrig',
      remove_sort: 'Sortierung entfernen',
      remove_pattern: 'Muster entfernen',
      form_ytdlp_format: 'yt-dlp Format (optional)',
      form_ytdlp_format_help: 'Leer = automatisch nach gewählter Videoqualität.',
      placeholder_ytdlp_format: 'Standard nach Videoqualität',
      form_impersonation: 'Browser-Impersonation (Chrome) verwenden – hilft bei Cloudflare-Schutz',
      form_sort_title: 'Sortierung',
      form_sort_default: 'Standard',
      form_ytdlp_sorts_help: 'URLs, die yt-dlp als Playlist/Liste versteht. Platzhalter: {base}, {page}.',
      form_format: 'Format (optional)',
      form_format_ph: 'z. B. bestvideo*[height<=1080]+bestaudio/best',
      field_sort_label: 'Bezeichnung (z. B. Beliebt)',
      field_sort_key_title: 'Technischer Schlüssel (a-z, 0-9, -)',
      field_sort_url_ph: 'Listen-URL ab Seite 2, z. B. {base}/page/{page}/?filter=popular',
      field_sort_first_ph: 'Erste Seite (optional), z. B. {base}/?filter=popular',
      form_name: 'Name *',
      form_name_ph: 'z. B. Meine Seite',
      form_slug: 'Slug (RTSP-Pfad)',
      form_slug_ph: 'auto aus Name',
      form_slug_help: 'RTSP-Pfad: <code>site-{slug}</code>',
      form_adapter: 'Adapter-Typ',
      form_base_url: 'Basis-URL',
      form_count: 'Videos vor Seitenwechsel (Mix)',
      form_count_help: 'Nur für den Mix; der eigene Seiten-Stream spielt nur diese Seite.',
      form_active: 'Aktiv',
      form_active_check: 'Im Mix &amp; als eigener Kanal',
      form_base_help_builtin: 'Für diese Seite i. d. R. unverändert.',
      form_base_help_other: 'Für relative Links, Referer-Header und Platzhalter {base}.',
      modal_edit_title: 'Seite bearbeiten',
      modal_add_title: 'Neue Seite hinzufügen',
      btn_save: 'Speichern',
      btn_create: 'Anlegen',
      btn_close: 'Schließen',
      modal_new_sort_label: 'Neue Sortierung',
      modal_new_pattern_label: 'Muster {n}',
      toast_settings_saved: 'Einstellungen gespeichert.',
      toast_next_video: 'Nächstes Video – Stream bleibt verbunden.',
      toast_repeat_on: 'Wiederholen eingeschaltet – aktuelles Video läuft in Schleife.',
      toast_repeat_off: 'Wiederholen ausgeschaltet – Rotation läuft weiter.',
      toast_next_site: 'Wechsle zu „{name}“ – Stream bleibt verbunden.',
      next_site_fallback: 'nächste Seite',
      presets_failed: 'Voreinstellungen konnten nicht geladen werden: ',
      toast_please_name: 'Bitte einen Namen angeben.',
      toast_base_url_invalid: 'Basis-URL muss mit http:// oder https:// beginnen.',
      toast_site_saved: 'Seite gespeichert.',
      toast_site_created: 'Seite angelegt.',
      logs_level_title: 'Mindest-Level',
    },
    en: {
      doc_title: 'tube2rtsp – web videos as an RTSP channel',
      format_label: 'Format',
      brand_sub: 'Web videos as an RTSP channel for your homelab',
      nav_logs: 'Logs',
      btn_next_video_tip: 'Next video',
      btn_repeat_tip: 'Repeat',
      btn_player_tip: 'Open player',
      mix_eyebrow: 'Mix channel',
      mix_title: 'One stream, all sites',
      mix_waiting: 'waiting …',
      copy_url: 'Copy URL',
      mix_now: 'Now playing',
      mix_rotation: 'Rotation',
      mix_next: 'Next',
      mix_playlist: 'Playlist',
      mix_seek_title: 'Click, drag, or use arrow keys to seek',
      pl_play_title: 'Play this video next',
      toast_play_selected: 'Playing “{title}” next.',
      pl_skip_title: 'Skip and mark as played',
      toast_skip: 'Skipped: {title}',
      mix_up_next: 'Up next',
      rotation_state_order: 'One after another',
      rotation_state_random: 'Mixed (random)',
      rotation_state_locked: 'Only {site}',
      rotation_pick_hint: 'Select a site to stream only from it. Click it again to clear the selection.',
      rotation_unlock_hint: 'Only {site} – click the site again to release.',
      rotation_click_lock: 'Stream only from {site}',
      rotation_click_release: 'Clear selection of {site}',
      toast_lock_site: 'Stream from now on only from {site}.',
      toast_unlock_site: 'Site rotation active again.',
      hint_passthrough: 'Pass-through: video is not re-encoded, audio is normalized to consistent loudness (AAC).',
      sites_title: 'Sites',
      sites_sub_order: 'In order = rotation in the mix: sites play one after another. Every enabled site also gets its own on-demand stream (starts on RTSP access).',
      sites_sub_random: 'Random = mixed rotation in the mix: sites are switched randomly. Every enabled site also gets its own on-demand stream (starts on RTSP access).',
      sites_sub_locked: 'Only {site} = the mix plays only videos from this site. Every enabled site also gets its own on-demand stream (starts on RTSP access).',
      btn_add_site: '+ Add site',
      sites_collapse: 'Collapse',
      sites_expand: 'Expand',
      logs_collapse: 'Collapse',
      logs_expand: 'Expand',
      settings_collapse: 'Collapse',
      settings_expand: 'Expand',
      sites_loading: 'Loading sites …',
      settings_eyebrow: 'Settings',
      settings_title: 'Playback & selection',
      set_quality_label: 'Video quality',
      set_quality_help: 'Resolution and quality of the sources. “Best” = highest available quality.',
      set_refresh_label: 'Reload lists',
      set_refresh_help: 'Lists are reloaded every X minutes; selection restarts at the top.',
      set_history_label: 'History: skip played',
      set_history_help: 'Number of already played videos skipped per site before repeating.',
      set_max_videos_label: 'Max videos per site (top N)',
      set_max_videos_help: 'Use only the first N of the sort order and stay within them. 0 = unlimited.',
      set_min_label: 'Minimum duration',
      set_min_help: 'Skip shorter videos. 0 = off.',
      set_max_label: 'Maximum duration',
      set_max_help: 'Skip longer videos. 0 = off.',
      set_videos_before_switch_label: 'Videos before site switch',
      set_videos_before_switch_help: 'How many videos play per site before the mix switches to the next site.',
      set_audio_sync_label: 'Audio offset',
      set_audio_sync_help: 'Positive = audio later, negative = earlier. 0 = in sync.',
      set_loudness_label: 'Volume level (relative to YouTube)',
      set_loudness_help: 'All videos are normalized to the same loudness.',
      set_preload_label: 'Videos to preload',
      set_preload_help: 'How many upcoming videos are fetched and prepared in the background. 0 = off.',
      set_download_limit_label: 'Max download speed',
      set_download_limit_help: 'Limit for all downloads in Mbit/s. 0 = unlimited.',
      set_rotation_label: 'Site rotation',
      set_rotation_order: 'In order',
      set_rotation_random: 'Random',
      set_rotation_help: 'In order: sites one after another as in the list. Random: after each site switch a random other enabled site is chosen.',
      set_rotation_order_tip: 'Site rotation: in order (follow the list)',
      set_rotation_random_tip: 'Site rotation: random (pick a random other active site)',
      set_ondemand_label: 'On-demand grace period',
      set_ondemand_help: 'Minutes without viewers before on-demand streams stop (mix when on-demand + site channels).',
      chk_mix_ondemand: 'Mix channel on-demand (starts on access, stops without viewers)',
      chk_reencode: 'Codec fallback to H.264',
      chk_reencode_help: 'Converts unknown video codecs to H.264 if needed.',
      chk_short_gop: 'Short-GOP for HLS (short keyframes)',
      chk_short_gop_help: 'Re-encodes videos with long keyframe intervals to H.264 with keyframes every 2 s during preload. More CPU load, but shorter HLS segments and more stable latency.',
      chk_hls_lowlatency: 'LL-HLS (low latency, experimental)',
      chk_hls_lowlatency_help: 'Shorter HLS parts for lower latency; not every TV player supports LL-HLS. Takes effect after a container restart.',
      settings_group_playlist: 'Playlist & selection',
      settings_group_preload: 'Preload & network',
      settings_group_playback: 'Playback & mix',
      rtsp_port_pre: 'The RTSP port (',
      rtsp_port_post: ') is set in the container/template.',
      btn_save_settings: 'Save settings',
      btn_clear_history: 'Forget played',
      toast_history_cleared: 'History cleared – all sites start again at the top of their sort order.',
      logs_eyebrow: 'Diagnostics',
      logs_title: 'Logs',
      log_level_title: 'Minimum level',
      btn_logs_refresh: 'Refresh',
      logs_loading: 'Loading logs …',
      footer_note: 'Only use sources whose use/sharing is permitted on your own network.',
      modal_page: 'Site',
      modal_close: 'Close',
      modal_test: 'Test',
      modal_cancel: 'Cancel',
      modal_save: 'Save',
      api_connect_failed: 'No connection to app: ',
      copy_not_possible: 'Copy not possible',
      copy_ok: 'Copied to clipboard.',
      copy_fail: 'Copy failed: ',
      conn_lost: 'Connection lost',
      prefetch_preparing: 'Preparing …',
      prefetch_loading: 'Loading …',
      mix_pill_stopped: 'stopped',
      mix_pill_playing: 'running',
      mix_pill_starting: 'starting …',
      mix_pill_paused: 'paused',
      mix_pill_error: 'Error',
      mix_pill_disabled: 'disabled',
      mix_pill_idle: 'On-demand · ready',
      mode_ondemand: 'On-Demand',
      mode_live: 'Live',
      mode_toggle_aria: 'Operating mode (On-Demand / Live)',
      toast_mode_saved: 'Mode: {mode}',
      mix_pill_wait_publisher: 'waiting for publisher',
      viewers_one: '1 viewer',
      viewers_many: '{n} viewers',
      viewers_clients_title: 'Streaming from: {clients}',
      meta_source: 'Source: {label}',
      mix_prefetch_next: 'Preparing next: ',
      mix_err_title: 'Stream error',
      mix_err_unknown: 'Unknown error',
      mix_disabled_title: 'Mix channel is disabled',
      mix_disabled_detail: 'Enable “Mix channel enabled” in the settings.',
      mix_idle_title: 'Mix channel is in on-demand mode',
      mix_idle_detail: 'Starts automatically on RTSP/HLS access and stops after {n} minutes without viewers.',
      mix_idle_cycle: 'Will be built when the mix channel starts.',
      mix_stopped_title: 'Mix channel is stopped',
      mix_stopped_detail: 'Restarting automatically …',
      mix_manual_stopped_detail: 'Stopped – press Play to start playback.',
      mix_loading_next: 'Loading next video …',
      mix_starting: 'Starting stream …',
      cycle_no_sites: 'No sites configured.',
      cycle_no_active: 'No active site – only enabled sites are used in the mix.',
      cycle_chip_current: 'Current site',
      cycle_chip_switch: 'Switch to “{name}” – stream stays connected, site is preloaded',
      toast_switch_site: 'Switching to “{name}” – stream stays connected.',
      cycle_page: 'Site {idx}/{total}: {name} · {v}/{limit} videos',
      cycle_switch_after: ' · switch after this video',
      cycle_random: ' · random',
      rotation_mode_saved: 'Site rotation: {mode}',
      pending_ready: 'Ready to play',
      pending_phase_waiting: 'Waiting',
      pending_phase_loading: 'Loading …',
      pending_phase_processing: 'Processing …',
      pending_loading: '(loading{pct})',
      pending_preparing: 'preparing{pct}: {site}{title}',
      confirm_delete: 'Really delete site “{name}”? Its own RTSP channel will be removed.',
      toast_site_deleted: 'Site “{name}” deleted.',
      toast_list_reloaded: 'Reloading list of “{name}”.',
      toast_stream_stopped: 'Stream “{name}” stopped.',
      toast_skip_site: 'Next video – stream “{name}” restarts, viewers may need to reconnect.',
      toast_site_enabled: 'Site enabled.',
      toast_site_disabled: 'Site disabled.',
      toast_sort_saved: 'Sort order saved – reloading list.',
      toast_count_saved: 'Count saved.',
      card_active_title: 'Enabled – in mix and own channel',
      card_disabled_title: 'Disabled',
      card_enabled_aria: 'Enabled',
      card_move_up: 'Move up',
      card_move_down: 'Move down',
      card_sort_label: 'Sort order',
      card_count_label: 'Videos before site switch',
      card_count_title: 'How many videos of this site play in the mix before switching to the next site.',
      card_copy: 'Copy',
      card_test: 'Test',
      card_refresh: 'Reload list',
      card_refresh_title: 'Reload list of this site (history is kept)',
      card_skip: '⏭ Next video',
      card_skip_title: 'Skip current video – this stream restarts, viewers may need to reconnect',
      card_stop: 'Stop stream',
      card_edit: 'Edit',
      card_delete: 'Delete',
      adapter_note: 'Sort options and video detection are built in; the base URL usually stays unchanged.',
      empty_sites_title: 'No sites yet',
      empty_sites_text: 'Add a site – as a custom HTML site, via yt-dlp or with a built-in adapter.',
      stream_disabled: 'disabled',
      stream_idle: 'On-demand – starts when a client connects',
      stream_starting: 'starting …',
      stream_running_viewers: 'running · {readers}',
      stream_running_no_viewers: 'running · no viewers',
      stream_error: 'Error: {msg}',
      stream_unknown: 'unknown',
      stream_stopped: 'stopped',
      site_no_active: 'No active video',
      site_disabled: 'Disabled',
      site_waiting_next: 'Waiting for next video …',
      site_no_viewers: 'No viewers connected',
      parts_history: 'History: {n}',
      parts_list_page: 'List: page {n}',
      parts_queued: '{n} queued',
      parts_failed: 'Errors: {n}',
      parts_list_loaded: 'List loaded {n}s ago',
      parts_preload: 'Preload: {n} ready',
      parts_preload_loading: ', loading{pct}',
      settings_saved: 'Settings saved.',
      logs_empty: 'No log entries.',
      logs_failed: 'Could not load logs: ',
      test_title: 'Test: {name}',
      test_testing: 'Testing …',
      test_running_badge: 'Test running …',
      test_success: 'Test successful',
      test_failed: 'Test failed',
      test_list_ok: 'List OK, video URL failed',
      test_page_count: '{n} videos on page 1',
      video_url: 'Video URL: {msg}',
      first_video_url: 'First video URL ({label})',
      standard: 'Default',
      impersonation_on: ' · impersonation on',
      quality_best: 'Best available quality',
      quality_1080: 'Max. 1080p',
      quality_720: 'Max. 720p',
      quality_480: 'Low (≤480p / SD)',
      form_template: 'Template',
      form_template_help: 'Template selects a starting configuration – everything can be adjusted afterwards.',
      form_custom_config: 'Custom configuration (do not change)',
      form_sorts_title: 'Sort orders & list URLs',
      form_sorts_help: 'Placeholders: {base} = base URL, {page} = page number (from 2). “First page” optional if page 1 has a different URL.',
      btn_add_sort: '+ Sort order',
      form_items_title: 'Video elements on the list page (CSS)',
      field_item_selector: 'Video element *',
      field_link_selector: 'Link inside',
      field_link_attr: 'Link attribute',
      field_title_selector: 'Title (optional)',
      field_duration_selector: 'Duration (optional)',
      form_resolve_title: 'Resolve video URL',
      form_resolve_help: 'On the video page: via regex pattern (fast, default) or via yt-dlp.',
      radio_regex: 'Regex pattern on the video page',
      radio_ytdlp: 'Use yt-dlp',
      form_patterns_help: 'Patterns are tried from top to bottom; high/low patterns are preferred depending on video quality.',
      btn_add_pattern: '+ Pattern',
      form_patterns_empty: 'No patterns yet – add one with “+ Pattern”.',
      pattern_label_ph: 'Label (e.g. High MP4)',
      pattern_regex_ph: 'Regex with capture group for the video URL, e.g. <source[^>]+src="([^"]+)">',
      quality_high: 'Quality: High',
      quality_low: 'Quality: Low',
      remove_sort: 'Remove sort order',
      remove_pattern: 'Remove pattern',
      form_ytdlp_format: 'yt-dlp format (optional)',
      form_ytdlp_format_help: 'Empty = automatic according to selected video quality.',
      placeholder_ytdlp_format: 'Default by video quality',
      form_impersonation: 'Use browser impersonation (Chrome) – helps with Cloudflare protection',
      form_sort_title: 'Sort order',
      form_sort_default: 'Default',
      form_ytdlp_sorts_help: 'URLs understood by yt-dlp as playlist/list. Placeholders: {base}, {page}.',
      form_format: 'Format (optional)',
      form_format_ph: 'e.g. bestvideo*[height<=1080]+bestaudio/best',
      field_sort_label: 'Label (e.g. Popular)',
      field_sort_key_title: 'Technical key (a-z, 0-9, -)',
      field_sort_url_ph: 'List URL from page 2, e.g. {base}/page/{page}/?filter=popular',
      field_sort_first_ph: 'First page (optional), e.g. {base}/?filter=popular',
      form_name: 'Name *',
      form_name_ph: 'e.g. My site',
      form_slug: 'Slug (RTSP path)',
      form_slug_ph: 'auto from name',
      form_slug_help: 'RTSP path: <code>site-{slug}</code>',
      form_adapter: 'Adapter type',
      form_base_url: 'Base URL',
      form_count: 'Videos before site switch (mix)',
      form_count_help: 'Mix only; the site’s own stream plays this site only.',
      form_active: 'Active',
      form_active_check: 'In mix &amp; as own channel',
      form_base_help_builtin: 'Usually unchanged for this site.',
      form_base_help_other: 'For relative links, referer header and {base} placeholders.',
      modal_edit_title: 'Edit site',
      modal_add_title: 'Add new site',
      btn_save: 'Save',
      btn_create: 'Create',
      btn_close: 'Close',
      modal_new_sort_label: 'New sort order',
      modal_new_pattern_label: 'Pattern {n}',
      toast_settings_saved: 'Settings saved.',
      toast_next_video: 'Next video – stream stays connected.',
      toast_repeat_on: 'Repeat enabled – current video loops continuously.',
      toast_repeat_off: 'Repeat disabled – rotation continues.',
      toast_next_site: 'Switching to “{name}” – stream stays connected.',
      next_site_fallback: 'next site',
      presets_failed: 'Could not load presets: ',
      toast_please_name: 'Please enter a name.',
      toast_base_url_invalid: 'Base URL must start with http:// or https://.',
      toast_site_saved: 'Site saved.',
      toast_site_created: 'Site created.',
    },
  };
  const LANG_KEY = 'tube2rtsp_lang';
  let LANG = 'de';
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === 'de' || saved === 'en') LANG = saved;
  } catch (e) { /* ignore */ }
  function t(key, vars) {
    const table = I18N[LANG] || I18N.de;
    let s = key in table ? table[key] : (key in I18N.de ? I18N.de[key] : key);
    if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : m));
    return s;
  }

  const ADAPTER_DESC_EN = {
    iamsissy: 'Built-in adapter for iamsissy.com: Popular, Most viewed, Newest, Longest.',
    hypnotube: 'Built-in adapter for hypnotube.com: Popular, Top rated, Most discussed, Newest and Longest – overall, today, week, month or year.',
    verytranny: 'Built-in adapter for verytranny.com: Popular, Newest.',
    tgtube: 'Built-in adapter for tgtube.com: Popular, Newest, Top rated, Random. Note: TGTube is an aggregator linking to external sources (many paywalled) – unplayable entries are skipped automatically.',
    xhamster: 'Built-in adapter for xhamster.com/shemale: Trending, Best (overall/daily/weekly/monthly), Most viewed, Newest, Most commented. Resolved via yt-dlp (H.264 preferred).',
    eporner: 'Built-in adapter for eporner.com/cat/shemale: Popular, Top weekly/monthly, Most viewed, Longest. Resolved via yt-dlp (non-AV1 preferred).',
    xvideos: 'Built-in adapter for de.xvideos.com/trans: trans video list with pagination, resolved via yt-dlp (HLS/MP4 up to selected quality).',
    html: 'Any site using CSS selectors for the list and regex (or yt-dlp) for the video URL.',
    ytdlp: 'List and resolution via yt-dlp – for sites supported by yt-dlp (including playlists/channels).',
  };

  function trLabel(label) {
    if (LANG === 'de' || !label) return label;
    let s = String(label);
    const map = [
      ['Beliebt – Monat (30 Tage)', 'Popular – month (30 days)'],
      ['Beliebt – Woche (7 Tage)', 'Popular – week (7 days)'],
      ['Beliebt – Heute (24 h)', 'Popular – today (24 h)'],
      ['Beliebt – Jahr (365 Tage)', 'Popular – year (365 days)'],
      ['Beliebt – Gesamt', 'Popular – all time'],
      ['Beliebt (Popular)', 'Popular'],
      ['Beliebt (Most viewed)', 'Popular (Most viewed)'],
      ['Meistgesehen (Most viewed)', 'Most viewed'],
      ['Meistgesehen (Most Viewed)', 'Most viewed'],
      ['Neueste (Newest)', 'Newest'],
      ['Neueste (Latest)', 'Newest (Latest)'],
      ['Neueste (New videos)', 'Newest (New videos)'],
      ['Neueste – Gesamt', 'Newest – all time'],
      ['Neueste – Heute (24 h)', 'Newest – today (24 h)'],
      ['Neueste – Woche (7 Tage)', 'Newest – week (7 days)'],
      ['Neueste – Monat (30 Tage)', 'Newest – month (30 days)'],
      ['Neueste – Jahr (365 Tage)', 'Newest – year (365 days)'],
      ['Längste (Longest)', 'Longest'],
      ['Längste – Monat (30 Tage)', 'Longest – month (30 days)'],
      ['Längste – Woche (7 Tage)', 'Longest – week (7 days)'],
      ['Längste – Jahr (365 Tage)', 'Longest – year (365 days)'],
      ['Längste – Heute (24 h)', 'Longest – today (24 h)'],
      ['Längste – Gesamt', 'Longest – all time'],
      ['Top bewertet – Monat (30 Tage)', 'Top rated – month (30 days)'],
      ['Top bewertet – Woche (7 Tage)', 'Top rated – week (7 days)'],
      ['Top bewertet – Heute (24 h)', 'Top rated – today (24 h)'],
      ['Top bewertet – Jahr (365 Tage)', 'Top rated – year (365 days)'],
      ['Top bewertet – Gesamt', 'Top rated – all time'],
      ['Top bewertet (Top rated videos)', 'Top rated (Top rated videos)'],
      ['Meistdiskutiert – Monat (30 Tage)', 'Most discussed – month (30 days)'],
      ['Meistdiskutiert – Woche (7 Tage)', 'Most discussed – week (7 days)'],
      ['Meistdiskutiert – Heute (24 h)', 'Most discussed – today (24 h)'],
      ['Meistdiskutiert – Jahr (365 Tage)', 'Most discussed – year (365 days)'],
      ['Meistdiskutiert – Gesamt', 'Most discussed – all time'],
      ['Trending (Startseite)', 'Trending (home)'],
      ['Beste Bewertung (Best)', 'Best rated (Best)'],
      ['Beste – Heute (Daily)', 'Best – today (daily)'],
      ['Beste – Woche (Weekly)', 'Best – week (weekly)'],
      ['Beste – Monat (Monthly)', 'Best – month (monthly)'],
      ['Meistkommentiert (Most commented)', 'Most commented'],
      ['Top – Woche (Weekly)', 'Top – week (weekly)'],
      ['Top – Monat (Monthly)', 'Top – month (monthly)'],
      ['Beliebt (Top)', 'Popular (Top)'],
      ['Trans (Startseite)', 'Trans (home)'],
      ['Zufällig (Random)', 'Random'],
      ['Beliebt (Popular videos)', 'Popular (Popular videos)'],
      ['Gesamt', 'All time'],
      ['Heute (24 h)', 'Today (24 h)'],
      ['Woche (7 Tage)', 'Week (7 days)'],
      ['Monat (30 Tage)', 'Month (30 days)'],
      ['Jahr (365 Tage)', 'Year (365 days)'],
    ];
    for (const [de, en] of map) if (s === de) return en;
    s = s.replace(/^Beliebt/, 'Popular').replace(/^Neueste/, 'Newest').replace(/^Längste/, 'Longest')
      .replace(/^Top bewertet/, 'Top rated').replace(/^Meistdiskutiert/, 'Most discussed')
      .replace(/ – Gesamt/, ' – all time').replace(/ – Monat \(30 Tage\)/, ' – month (30 days)')
      .replace(/ – Woche \(7 Tage\)/, ' – week (7 days)').replace(/ – Heute \(24 h\)/, ' – today (24 h)')
      .replace(/ – Jahr \(365 Tage\)/, ' – year (365 days)');
    return s;
  }

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const deepCopy = (obj) => JSON.parse(JSON.stringify(obj ?? {}));
  const esc = (value) => String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const S = {
    status: null,
    presets: null,
    modal: null,
    lastSitesSig: '',
    busy: false,
    settingsPopulated: false,
    logLevel: 'INFO',
    logsSig: '',
    mixPos: null,
    seekDrag: null,
    seekBusy: false,
    sitesCollapsed: false,
    logsCollapsed: false,
    settingsCollapsed: false,
    offline: false,
  };

  // ------------------------------------------------------------------ Basics
  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch(path, init);
    } catch (e) {
      throw new Error(t('api_connect_failed') + e.message);
    }
    let data = null;
    const text = await resp.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
    if (!resp.ok) {
      let msg = data && data.detail ? data.detail : (text || `HTTP ${resp.status}`);
      if (typeof msg !== 'string') msg = JSON.stringify(msg);
      throw new Error(msg);
    }
    return data;
  }

  let toastTimer = null;
  function toast(message, isError = false) {
    const el = $('#toast');
    el.textContent = message;
    el.classList.toggle('error', !!isError);
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), isError ? 5200 : 2800);
  }

  function fmtDur(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }

  function hostBracket(host) {
    return host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
  }

  function rtspUrl(path) {
    const port = (S.status && S.status.rtsp && S.status.rtsp.port) || 8554;
    return `rtsp://${hostBracket(location.hostname)}:${port}/${path}`;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        let ok = false;
        try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
        document.body.removeChild(ta);
        if (!ok) throw new Error(t('copy_not_possible'));
      }
      toast(t('copy_ok'));
    } catch (e) {
      toast(t('copy_fail') + e.message, true);
    }
  }

  // ------------------------------------------------------------------ Status -> UI
  async function refreshStatus() {
    if (S.busy) return;
    S.busy = true;
    try {
      const st = await api('/api/status');
      S.status = st;
      S.offline = false;
      if (S.presets && !S.settingsPopulated) {
        populateSettings();
        S.settingsPopulated = true;
      }
      renderTopbar();
      renderMix();
      const sig = JSON.stringify(st.sites.map((s) => [
        s.id, s.name, s.slug, s.adapter, s.enabled, s.base_url, s.sort, s.count_before_switch, s.order, s.config, s.sorts,
      ]));
      if (sig !== S.lastSitesSig) {
        S.lastSitesSig = sig;
        renderSites();
      }
      updateSitesDynamic();
    } catch (e) {
      if (!S.offline) {
        S.offline = true;
        toast(t('conn_lost'), true);
      }
    } finally {
      S.busy = false;
    }
  }

  async function refreshBurst(durationMs = 2600, stepMs = 250) {
    const t0 = performance.now();
    while (performance.now() - t0 < durationMs) {
      await new Promise((r) => setTimeout(r, stepMs));
      await refreshStatus();
    }
  }

  function updateSitesToggle(persist = false) {
    const list = $('#sites-list');
    const btn = $('#btn-toggle-sites');
    if (!list || !btn) return;
    const collapsed = !!S.sitesCollapsed;
    list.classList.toggle('hidden', collapsed);
    const addBtn = $('#btn-add-site');
    if (addBtn) addBtn.classList.toggle('hidden', collapsed);
    btn.classList.toggle('collapsed', collapsed);
    btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    const label = collapsed ? t('sites_expand') : t('sites_collapse');
    btn.title = label;
    btn.setAttribute('aria-label', label);
    if (persist) {
      try { localStorage.setItem('tube2rtsp_sites_collapsed', collapsed ? '1' : '0'); } catch (e) { /* ignore */ }
    }
  }

  function updateLogsToggle(persist = false) {
    const view = $('#logs-view');
    const btn = $('#btn-toggle-logs');
    if (!view || !btn) return;
    const collapsed = !!S.logsCollapsed;
    view.classList.toggle('hidden', collapsed);
    btn.classList.toggle('collapsed', collapsed);
    btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    const label = collapsed ? t('logs_expand') : t('logs_collapse');
    btn.title = label;
    btn.setAttribute('aria-label', label);
    if (persist) {
      try { localStorage.setItem('tube2rtsp_logs_collapsed', collapsed ? '1' : '0'); } catch (e) { /* ignore */ }
    }
  }

  function updateSettingsToggle(persist = false) {
    const form = $('#settings-form');
    const btn = $('#btn-toggle-settings');
    if (!form || !btn) return;
    const collapsed = !!S.settingsCollapsed;
    form.classList.toggle('hidden', collapsed);
    btn.classList.toggle('collapsed', collapsed);
    btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    const label = collapsed ? t('settings_expand') : t('settings_collapse');
    btn.title = label;
    btn.setAttribute('aria-label', label);
    const clearBtn = $('#btn-clear-history');
    if (clearBtn) clearBtn.classList.toggle('hidden', collapsed);
    if (persist) {
      try { localStorage.setItem('tube2rtsp_settings_collapsed', collapsed ? '1' : '0'); } catch (e) { /* ignore */ }
    }
  }

  function renderTopbar() {
    const st = S.status;
    if (!st) return;
    const ver = $('#app-version');
    if (ver) ver.textContent = st.version ? 'v' + st.version : '';
  }

  function trBackend(detail) {
    if (!detail) return '';
    if (LANG === 'de') return detail;
    let s = String(detail);
    const map = [
      ['Lädt herunter …', 'Downloading …'],
      ['Löse Video-URL auf …', 'Resolving video URL …'],
      ['Prüfe Video …', 'Checking video …'],
      ['Lade mit yt-dlp …', 'Downloading with yt-dlp …'],
      ['Warte auf vorab geladenes Video …', 'Waiting for preloaded video …'],
      ['Warte auf nächstes Video …', 'Waiting for next video …'],
      ['Warte auf Videos …', 'Waiting for videos …'],
      ['Starte Stream …', 'Starting stream …'],
      ['Startbild', 'Title card'],
      ['Bereit', 'Ready'],
    ];
    for (const [de, en] of map) {
      if (s.startsWith(de)) { s = en + s.slice(de.length); break; }
    }
    return s;
  }

  function prefetchText(pf) {
    if (!pf) return '';
    let txt = trBackend(pf.detail) || t('prefetch_preparing');
    if (pf.pct !== null && pf.pct !== undefined) txt = `${trBackend(pf.detail) || t('prefetch_loading')} · ${pf.pct} %`;
    if (pf.title) txt += ` – ${pf.site_name ? pf.site_name + ': ' : ''}${pf.title}`;
    return txt;
  }

  // Status-Icons (Ladekringel = lädt, Zahnrad = wird bearbeitet, Haken = fertig)
  const ICON_SPINNER = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9"/></svg>';
  const ICON_GEAR = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>';
  const ICON_CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  const ICON_X = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  const ICON_WAIT = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';

  function stepPhase(detail, fallback = 'processing') {
    const d = String(detail || '').trim().toLowerCase();
    if (/^(lade|lädt|downloading|loading)/.test(d)) return 'loading';
    return fallback;
  }

  function prefetchPhase(pf) {
    if (!pf) return 'processing';
    if (pf.phase === 'loading' || pf.phase === 'processing' || pf.phase === 'ready') return pf.phase;
    if (pf.stage === 'download') return 'loading';
    return stepPhase(pf.detail, 'processing');
  }

  function phaseIcon(phase) {
    if (phase === 'waiting') {
      const label = esc(t('pending_phase_waiting'));
      return `<span class="p-icon p-wait" role="img" title="${label}" aria-label="${label}">${ICON_WAIT}</span>`;
    }
    if (phase === 'loading') {
      const label = esc(t('pending_phase_loading'));
      return `<span class="p-icon p-spinner" role="img" title="${label}" aria-label="${label}">${ICON_SPINNER}</span>`;
    }
    if (phase === 'ready') {
      const label = esc(t('pending_ready'));
      return `<span class="p-icon p-check" role="img" title="${label}" aria-label="${label}">${ICON_CHECK}</span>`;
    }
    const label = esc(t('pending_phase_processing'));
    return `<span class="p-icon p-gear" role="img" title="${label}" aria-label="${label}">${ICON_GEAR}</span>`;
  }

  function viewerDevice(ua) {
    const s = String(ua || '').toLowerCase();
    if (!s) return '';
    if (s.includes('androidxmedia3') || s.includes('exoplayer')) return 'Android (Media3)';
    if (s.includes('libvlc') || s.includes('vlc')) return 'VLC';
    if (s.includes('lavf') || s.includes('ffmpeg')) return 'ffmpeg';
    if (s.includes('applecoremedia')) return 'Apple Player';
    if (s.includes('safari') && !s.includes('chrome') && !s.includes('chromium')) return 'Safari';
    if (s.includes('edg/')) return 'Edge';
    if (s.includes('firefox')) return 'Firefox';
    if (s.includes('chrome') || s.includes('chromium')) return 'Chrome';
    if (s.includes('curl')) return 'curl';
    return '';
  }

  function viewerClients(stream) {
    const list = Array.isArray(stream && stream.reader_clients) ? stream.reader_clients : [];
    const seen = new Set();
    const out = [];
    for (const c of list) {
      const ip = String((c && c.ip) || '').trim();
      if (!ip) continue;
      const ua = String((c && c.user_agent) || '').trim();
      const key = ip + '|' + ua;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ ip, ua, device: viewerDevice(ua), protocol: String((c && c.protocol) || '').trim() });
    }
    return out;
  }

  function viewerIps(clients) {
    return [...new Set(clients.map((c) => c.ip))];
  }

  function viewerIpsText(ips) {
    if (!ips.length) return '';
    return ips.length === 1 ? ips[0] : `${ips[0]} +${ips.length - 1}`;
  }

  function viewerTitle(clients) {
    const seen = new Set();
    const rows = [];
    for (const c of clients) {
      const base = c.device ? `${c.ip} · ${c.device}` : c.ip;
      const full = c.ua ? `${base} (${c.ua})` : base;
      if (seen.has(full)) continue;
      seen.add(full);
      rows.push(full);
    }
    return rows.length ? t('viewers_clients_title', { clients: rows.join(', ') }) : '';
  }

  function renderMix() {
    const st = S.status;
    if (!st) return;
    const mt = st.mix || {};
    const status = mt.status || 'stopped';
    const enabled = st.settings && st.settings.mix_enabled;
    const pill = $('#mix-status-pill');
    let pcls = 'pill-muted';
    let ptext = t('mix_pill_stopped');
    if (status === 'playing') { pcls = 'pill-green'; ptext = t('mix_pill_playing'); }
    else if (status === 'starting') { pcls = 'pill-amber'; ptext = t('mix_pill_starting'); }
    else if (status === 'paused') { pcls = 'pill-amber'; ptext = t('mix_pill_paused'); }
    else if (status === 'error') { pcls = 'pill-red'; ptext = t('mix_pill_error'); }
    else if (status === 'idle') { pcls = 'pill-muted'; ptext = t('mix_pill_idle'); }
    else if (status === 'disabled' || enabled === false) { pcls = 'pill-muted'; ptext = t('mix_pill_disabled'); }
    if (status === 'playing' && mt.live === false) { pcls = 'pill-amber'; ptext = t('mix_pill_wait_publisher'); }
    const clients = viewerClients(mt);
    const viewers = mt.readers === 1 ? t('viewers_one') : t('viewers_many', { n: mt.readers });
    const clientHtml = (c) => {
      const ip = esc(String(c.ip || ''));
      const proto = String(c.protocol || '').trim().toUpperCase();
      return proto ? `${ip} · <span class="pill-proto">${esc(proto)}</span>` : ip;
    };
    const multiLine = !!(status === 'playing' && mt.readers > 1);
    pill.className = 'pill ' + pcls + (multiLine ? ' pill-multi' : '');
    if (multiLine) {
      const ipLines = clients.map((c) => `<span class="pill-ip">${clientHtml(c)}</span>`).join('');
      pill.innerHTML = `<span class="dot"></span><span class="pill-body"><span class="pill-text">${esc(ptext)} · ${esc(viewers)}</span>${ipLines}</span>`;
    } else {
      const head = `${ptext}${(status === 'playing' && mt.readers) ? ` · ${viewers}` : ''}`;
      const clientLine = clients.length ? ` · ${clientHtml(clients[0])}` : '';
      pill.innerHTML = `<span class="dot"></span><span class="pill-text">${esc(head)}${clientLine}</span>`;
    }
    pill.title = (status === 'playing' && mt.readers && clients.length) ? viewerTitle(clients) : '';

    const urlEl = $('#mix-url');
    urlEl.textContent = rtspUrl((st.rtsp && st.rtsp.mix_path) || 'tube2rtsp');

    const rotRandom = ((st.settings && st.settings.site_rotation_mode) || 'order') === 'random';
    const lockedSiteId = mt.locked_site_id || '';
    const sitesSub = $('#sites-sub');
    if (sitesSub) {
      sitesSub.textContent = lockedSiteId
        ? t('sites_sub_locked', { site: mt.locked_site_name || '–' })
        : t(rotRandom ? 'sites_sub_random' : 'sites_sub_order');
    }
    document.querySelectorAll('#mix-rotation-mode .mode-btn').forEach((b) => {
      const active = (b.dataset.rotationMode === 'random') === rotRandom;
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
      b.disabled = !!lockedSiteId || enabled === false;
    });
    const onDemand = ((st.settings && st.settings.mix_on_demand) !== false);
    document.querySelectorAll('#mix-mode-toggle .mode-btn').forEach((b) => {
      const active = (b.dataset.mixMode === 'live') === !onDemand;
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
      b.disabled = enabled === false;
    });
    const mixRunning = ['playing', 'starting'].includes(status);
    const mixActive = ['playing', 'starting', 'paused'].includes(status);
    const nextVideoBtn = $('#btn-mix-next-video');
    if (nextVideoBtn) {
      nextVideoBtn.disabled = !(enabled !== false && mixRunning);
      nextVideoBtn.dataset.tip = t('btn_next_video_tip');
      nextVideoBtn.setAttribute('aria-label', t('btn_next_video_tip'));
    }
    const repeatVideoBtn = $('#btn-mix-repeat-video');
    if (repeatVideoBtn) {
      const repeatOn = !!mt.repeat;
      const cur = mt.current;
      const curReal = !!(cur && !cur.system);
      repeatVideoBtn.disabled = !(enabled !== false && mixRunning && (repeatOn || curReal));
      repeatVideoBtn.classList.toggle('btn-primary', repeatOn);
      repeatVideoBtn.classList.toggle('is-active', repeatOn);
      repeatVideoBtn.setAttribute('aria-pressed', repeatOn ? 'true' : 'false');
      repeatVideoBtn.dataset.tip = t('btn_repeat_tip');
      repeatVideoBtn.setAttribute('aria-label', t('btn_repeat_tip'));
    }
    const titleEl = $('#mix-title');
    const badgeEl = $('#mix-site-badge');
    const metaEl = $('#mix-meta');
    const bar = $('#mix-progress-bar');
    const trackEl = $('#mix-progress-track');
    const knobEl = $('#mix-progress-knob');
    const thumbWrap = $('#mix-thumb-wrap');
    const thumbImg = $('#mix-thumb');
    const posEl = $('#mix-position');
    const durEl = $('#mix-duration');
    const detailEl = $('#mix-detail');
    const cur = mt.current;

    if (cur) {
      titleEl.textContent = cur.title || '–';
      titleEl.classList.toggle('loading', !!cur.system);
      if (thumbWrap && thumbImg) {
        const showThumb = !cur.system && cur.has_thumb && cur.uid;
        thumbWrap.classList.toggle('hidden', !showThumb);
        if (showThumb) {
          const src = '/api/thumb?uid=' + encodeURIComponent(cur.uid) + '&v=2';
          if (thumbImg.dataset.src !== src) {
            thumbImg.dataset.src = src;
            thumbImg.style.display = '';
            thumbImg.src = src;
          }
        } else {
          thumbImg.dataset.src = '';
          thumbImg.removeAttribute('src');
        }
      }
      if (cur.system || !cur.site_name) {
        badgeEl.classList.add('hidden');
      } else {
        badgeEl.classList.remove('hidden');
        badgeEl.textContent = cur.site_name;
      }
      const meta = [];
      if (cur.width && cur.height) meta.push(`${cur.width}×${cur.height}`);
      if (cur.vcodec) meta.push(cur.vcodec + (cur.reencoded ? ' → H.264' : ''));
      if (cur.label && !cur.system) meta.push(t('meta_source', { label: cur.label }));
      if (cur.size) meta.push(`${(cur.size / 1048576).toFixed(1)} MB`);
      metaEl.textContent = meta.join(' · ');
      bar.classList.remove('active');
      const dur = Number(cur.duration) || 0;
      const pos = Math.min(dur || 0, Number(cur.position) || 0);
      if (S.mixPos && S.mixPos.key === (cur.title + '|' + cur.started_at)) {
        S.mixPos.posBase = pos;
        S.mixPos.perfBase = performance.now();
      } else {
        S.mixPos = { key: cur.title + '|' + cur.started_at, posBase: pos, perfBase: performance.now(), dur };
      }
      const pct = dur > 0 ? Math.min(100, (pos / dur) * 100) : 0;
      const canSeek = !cur.system && dur > 1 && enabled !== false && mixActive && !mt.repeat;
      if (trackEl) {
        trackEl.classList.toggle('interactive', !!canSeek);
        trackEl.setAttribute('aria-valuemax', String(Math.round(dur)));
        trackEl.setAttribute('aria-valuenow', String(Math.round(pos)));
        if (canSeek) {
          trackEl.setAttribute('tabindex', '0');
          trackEl.setAttribute('aria-label', t('mix_seek_title'));
          trackEl.title = t('mix_seek_title');
        } else {
          trackEl.removeAttribute('tabindex');
          trackEl.removeAttribute('aria-label');
          trackEl.removeAttribute('title');
        }
      }
      if (!S.seekDrag) {
        bar.style.width = pct + '%';
        posEl.textContent = fmtDur(pos);
        if (knobEl) knobEl.style.left = pct + '%';
      }
      durEl.textContent = fmtDur(dur);
      detailEl.innerHTML = cur.system && mt.detail
        ? phaseIcon(stepPhase(mt.detail)) + `<span>${esc(trBackend(mt.detail))}</span>`
        : '';
      detailEl.classList.remove('error');
    } else {
      S.mixPos = null;
      if (thumbWrap) thumbWrap.classList.add('hidden');
      if (thumbImg) { thumbImg.dataset.src = ''; thumbImg.removeAttribute('src'); }
      if (trackEl) {
        trackEl.classList.remove('interactive');
        trackEl.removeAttribute('tabindex');
        trackEl.removeAttribute('aria-label');
        trackEl.removeAttribute('title');
      }
      if (knobEl) knobEl.style.left = '0%';
      const pf = mt.prefetch;
      badgeEl.classList.add('hidden');
      metaEl.textContent = '';
      let idleMode = false;
      if (status === 'error') {
        titleEl.textContent = t('mix_err_title');
        detailEl.textContent = mt.last_error || trBackend(mt.detail) || t('mix_err_unknown');
        detailEl.classList.add('error');
      } else if (status === 'disabled' || enabled === false) {
        titleEl.textContent = t('mix_disabled_title');
        detailEl.textContent = t('mix_disabled_detail');
        detailEl.classList.remove('error');
      } else if (status === 'idle') {
        const mins = (st.settings && st.settings.ondemand_minutes) || 5;
        titleEl.textContent = t('mix_idle_title');
        detailEl.textContent = t('mix_idle_detail', { n: mins });
        detailEl.classList.remove('error');
        idleMode = true;
      } else if (status === 'stopped') {
        titleEl.textContent = t('mix_stopped_title');
        detailEl.textContent = mt.manual_stopped ? t('mix_manual_stopped_detail') : t('mix_stopped_detail');
        detailEl.classList.remove('error');
      } else {
        titleEl.textContent = pf ? t('mix_loading_next') : (trBackend(mt.detail) || t('mix_starting'));
        const detText = prefetchText(pf) || trBackend(mt.detail) || '';
        if (detText) {
          const ph = pf ? prefetchPhase(pf)
            : stepPhase(mt.detail, status === 'starting' ? 'processing' : 'loading');
          detailEl.innerHTML = phaseIcon(ph) + `<span>${esc(detText)}</span>`;
        } else {
          detailEl.textContent = '';
        }
        detailEl.classList.remove('error');
      }
      if (idleMode) {
        titleEl.classList.remove('loading');
        bar.classList.remove('active');
        bar.style.width = '0%';
      } else {
        titleEl.classList.add('loading');
        bar.classList.add('active');
      }
      posEl.textContent = '0:00';
      durEl.textContent = '0:00';
    }

    // Rotationsfeld: Seite auswählen (nur diese Seite) oder Rotation (nacheinander/gemischt)
    const rotStateEl = $('#mix-rotation-state');
    const lockHint = $('#mix-lock-hint');
    const sitesEl = $('#mix-lock-sites');
    const cyc = mt.cycle || {};
    const lockedId = lockedSiteId;
    const lockedName = mt.locked_site_name || '';
    const curSiteId = (cur && cur.site_id) || cyc.current_site_id || '';
    const nextSiteId = (!lockedId && mt.running !== false && cyc.next_site_id && cyc.next_site_id !== curSiteId)
      ? cyc.next_site_id : '';
    if (rotStateEl) {
      rotStateEl.textContent = lockedId
        ? t('rotation_state_locked', { site: lockedName || '–' })
        : t(rotRandom ? 'rotation_state_random' : 'rotation_state_order');
    }
    if (lockHint) {
      lockHint.textContent = lockedId
        ? t('rotation_unlock_hint', { site: lockedName || '–' })
        : t('rotation_pick_hint');
    }
    if (sitesEl) {
      const allSites = (st.sites || []).slice().sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
      sitesEl.innerHTML = allSites.map((site) => {
        const active = lockedId && site.id === lockedId;
        const current = !lockedId && curSiteId && site.id === curSiteId;
        const next = !lockedId && nextSiteId && site.id === nextSiteId;
        const tip = active
          ? t('rotation_click_release', { site: site.name })
          : t('rotation_click_lock', { site: site.name });
        return `<button type="button" class="lock-site-chip${active ? ' active' : ''}${current ? ' current' : ''}${next ? ' next' : ''}" data-lock-site="${esc(site.id)}" ${site.enabled === false ? 'disabled' : ''} aria-pressed="${active ? 'true' : 'false'}" title="${esc(tip)}">${esc(site.name)}</button>`;
      }).join('');
    }

    // Playlist unter „Läuft gerade“: Nächstes + Danach (ohne das laufende Video)
    const playlistEl = $('#mix-playlist');
    const upcoming = Array.isArray(mt.upcoming) ? mt.upcoming : (mt.pending || []);
    const playlistItems = upcoming.slice();
    if (!playlistItems.length && mt.prefetch && mt.prefetch.title) {
      const pf = mt.prefetch;
      playlistItems.push({
        title: pf.title, site_name: pf.site_name || '', state: 'preparing',
        phase: prefetchPhase(pf), pct: pf.pct, detail: pf.detail || '',
      });
    }
    const playlistItemHtml = (p, idx) => {
      let dur = '';
      if (p.duration !== null && p.duration !== undefined && p.duration !== '') {
        const dtxt = typeof p.duration === 'number' ? fmtDur(p.duration) : String(p.duration).replace(/\s+/g, ' ').trim();
        if (dtxt) dur = `<span class="p-dur">${esc(dtxt)}</span>`;
      }
      let phase = p.phase;
      if (!phase) {
        if (p.state === 'ready' || p.state === 'queued') phase = 'ready';
        else if (p.state === 'waiting') phase = 'waiting';
        else if (p.state === 'preparing') phase = stepPhase(p.detail, 'processing');
        else phase = 'ready';
      }
      let state = phaseIcon(phase);
      if (phase === 'loading' && p.pct !== null && p.pct !== undefined) {
        state += `<span class="p-pct">${p.pct} %</span>`;
      }
      const badge = idx === 0 ? `<span class="pl-next-badge">${esc(t('mix_next'))}</span>` : '';
      const selectable = !!(p.uid && phase === 'ready');
      const attrs = selectable
        ? ` class="pl-item is-selectable${idx === 0 ? ' is-next' : ''}" data-play-uid="${esc(p.uid)}" role="button" tabindex="0" title="${esc(t('pl_play_title'))}" aria-label="${esc(t('pl_play_title') + ': ' + (p.title || ''))}"`
        : ` class="pl-item${idx === 0 ? ' is-next' : ''}"`;
      const thumb = (p.has_thumb && p.uid)
        ? `<img class="pl-thumb" src="/api/thumb?uid=${encodeURIComponent(p.uid)}&v=2" alt="" loading="lazy" onerror="this.remove()">`
        : '';
      const skipBtn = p.uid
        ? `<button type="button" class="pl-skip" data-skip-uid="${esc(p.uid)}" title="${esc(t('pl_skip_title'))}" aria-label="${esc(t('pl_skip_title'))}">${ICON_X}</button>`
        : '';
      return `<li${attrs}>`
        + `<span class="pl-idx">${idx + 1}</span>`
        + `<span class="pl-thumb-wrap" aria-hidden="true"><span class="pl-thumb-ph">▶</span>${thumb}</span>`
        + `<div class="pl-body"><div class="pl-line">${badge}<span class="p-site">${esc(p.site_name || '')}</span>${dur}</div>`
        + `<div class="pl-title">${esc(p.title || '')}</div></div>`
        + `<span class="pl-status">${state}${skipBtn}</span></li>`;
    };
    playlistEl.innerHTML = playlistItems.length
      ? playlistItems.map((p, idx) => playlistItemHtml(p, idx)).join('')
      : '<li class="pl-empty muted">–</li>';
    // Beim Video-Wechsel: aktuelles Video rückt nach oben, Playlist-Einträge rücken auf.
    const curKey = cur
      ? `${cur.system ? 'sys' : 'vid'}|${cur.site_id || ''}|${cur.title || ''}|${cur.started_at || ''}`
      : 'none';
    const prevKey = S.mixNowKey;
    S.mixNowKey = curKey;
    const switched = prevKey !== undefined && prevKey !== curKey && !!cur && !cur.system;
    if (switched) {
      const curEl = $('#mix-current');
      if (curEl) {
        curEl.classList.remove('swap-up');
        void curEl.offsetWidth;
        curEl.classList.add('swap-up');
      }
      playlistEl.querySelectorAll('li.pl-item').forEach((li, idx) => {
        li.style.animationDelay = `${Math.min(idx, 6) * 35}ms`;
        li.classList.add('shift-up');
      });
    }
  }

  function mixSeekVisual(ratio, pos) {
    const pct = Math.max(0, Math.min(100, (ratio || 0) * 100));
    const bar = $('#mix-progress-bar');
    if (bar) bar.style.width = pct + '%';
    const knob = $('#mix-progress-knob');
    if (knob) knob.style.left = pct + '%';
    const posEl = $('#mix-position');
    if (posEl && pos !== undefined) posEl.textContent = fmtDur(pos);
    const track = $('#mix-progress-track');
    if (track && pos !== undefined) track.setAttribute('aria-valuenow', String(Math.round(pos)));
  }

  function mixSeekDuration() {
    if (S.mixPos && Number(S.mixPos.dur) > 0) return Number(S.mixPos.dur);
    const cur = S.status && S.status.mix && S.status.mix.current;
    return cur ? Number(cur.duration) || 0 : 0;
  }

  async function submitMixSeek(position) {
    const dur = mixSeekDuration();
    if (!(dur > 1) || S.seekBusy) return;
    const target = Math.max(0, Math.min(Math.max(0, dur - 0.2), position));
    S.seekBusy = true;
    if (S.mixPos) { S.mixPos.posBase = target; S.mixPos.perfBase = performance.now(); }
    mixSeekVisual(target / dur, target);
    try {
      const res = await api('/api/mix/seek', { method: 'POST', body: JSON.stringify({ position: target }) });
      const actual = Number(res.position);
      if (Number.isFinite(actual) && S.mixPos && S.mixPos.dur > 0) {
        S.mixPos.posBase = actual;
        S.mixPos.perfBase = performance.now();
        mixSeekVisual(actual / S.mixPos.dur, actual);
      }
      await refreshStatus();
    } catch (err) {
      toast(err.message, true);
      await refreshStatus();
    } finally {
      S.seekBusy = false;
    }
  }

  function tickMixProgress() {
    if (!S.mixPos || !S.status || !S.status.mix || !S.status.mix.current) return;
    if (S.seekDrag) return;
    if (S.status.mix.status === 'paused') return;
    const base = S.mixPos;
    const dur = Number(base.dur) || 0;
    const pos = Math.min(dur || 0, base.posBase + (performance.now() - base.perfBase) / 1000);
    const pct = dur > 0 ? Math.min(100, (pos / dur) * 100) : 0;
    const bar = $('#mix-progress-bar');
    if (bar) bar.style.width = pct + '%';
    const posEl = $('#mix-position');
    if (posEl) posEl.textContent = fmtDur(pos);
    const knob = $('#mix-progress-knob');
    if (knob) knob.style.left = pct + '%';
    const track = $('#mix-progress-track');
    if (track) track.setAttribute('aria-valuenow', String(Math.round(pos)));
  }

  // ------------------------------------------------------------------ Seiten-Liste
  function siteCardHtml(s, idx, total) {
    const ad = (S.presets && S.presets.adapters && S.presets.adapters[s.adapter] && S.presets.adapters[s.adapter].label) || s.adapter;
    const sortOpts = (s.sorts || []).map((o) => `<option value="${esc(o.key)}" ${o.key === s.sort ? 'selected' : ''}>${esc(trLabel(o.label))}</option>`).join('');
    const rtsp = rtspUrl(s.path);
    const on = !!s.enabled;
    return `
    <article class="card site-card ${on ? '' : 'disabled'}" data-site-id="${esc(s.id)}" data-path="${esc(s.path)}">
      <div class="site-head">
        <div class="site-title">
          <span class="order">#${idx + 1}</span>
          <h3>${esc(s.name)}</h3>
          <span class="badge gray">${esc(ad)}</span>
        </div>
        <div class="site-head-actions">
          <label class="switch" title="${esc(on ? t('card_active_title') : t('card_disabled_title'))}">
            <input type="checkbox" data-change="enabled" ${on ? 'checked' : ''} aria-label="${esc(t('card_enabled_aria'))}">
            <span class="slider"></span>
          </label>
          <button class="icon-btn" type="button" data-action="move-up" title="${esc(t('card_move_up'))}" ${idx === 0 ? 'disabled' : ''}>↑</button>
          <button class="icon-btn" type="button" data-action="move-down" title="${esc(t('card_move_down'))}" ${idx === total - 1 ? 'disabled' : ''}>↓</button>
        </div>
      </div>
      <div class="site-url" title="${esc(s.base_url || '')}">${esc(s.base_url || '–')}</div>
      <div class="site-controls">
        <label>${esc(t('card_sort_label'))}
          <select data-change="sort">${sortOpts}</select>
        </label>
      </div>
      <div class="site-stream">
        <div class="url-row small">
          <code class="js-site-url">${esc(rtsp)}</code>
          <button class="btn btn-small" type="button" data-copy-text="${esc(rtsp)}">${esc(t('card_copy'))}</button>
        </div>
        <div class="stream-line js-stream-line"><span class="dot"></span><span class="js-stream-text">…</span></div>
        <div class="js-site-now site-now empty">–</div>
        <div class="progress"><div class="progress-bar js-site-bar" style="width:0%"></div></div>
        <div class="progress-meta"><span class="js-site-pos">0:00</span><span class="js-site-dur">0:00</span></div>
        <div class="site-runtime js-runtime"></div>
      </div>
      <div class="site-actions">
        <button class="btn" type="button" data-action="test">${esc(t('card_test'))}</button>
        <button class="btn" type="button" data-action="refresh" title="${esc(t('card_refresh_title'))}">${esc(t('card_refresh'))}</button>
        <button class="btn" type="button" data-action="skip" hidden title="${esc(t('card_skip_title'))}">${esc(t('card_skip'))}</button>
        <button class="btn btn-danger" type="button" data-action="stop" hidden>${esc(t('card_stop'))}</button>
        <span class="spacer"></span>
        <button class="btn" type="button" data-action="edit">${esc(t('card_edit'))}</button>
        <button class="btn btn-danger" type="button" data-action="delete">${esc(t('card_delete'))}</button>
      </div>
    </article>`;
  }

  function renderSites() {
    const st = S.status;
    const host = $('#sites-list');
    if (!st) return;
    const sites = st.sites || [];
    if (!sites.length) {
      host.innerHTML = `<div class="card empty-state">
        <h3>${esc(t('empty_sites_title'))}</h3>
        <p style="margin-top:6px">${esc(t('empty_sites_text'))}</p>
      </div>`;
      return;
    }
    host.innerHTML = sites.map((s, i) => siteCardHtml(s, i, sites.length)).join('');
  }

  function siteStreamLine(stream, enabled) {
    const status = (stream && stream.status) || 'idle';
    const readers = (stream && stream.readers) || 0;
    const rtxt = readers === 1 ? t('viewers_one') : t('viewers_many', { n: readers });
    if (!enabled || status === 'disabled') return { cls: '', text: t('stream_disabled') };
    if (status === 'idle') return { cls: '', text: t('stream_idle') };
    if (status === 'starting') return { cls: 'starting', text: t('stream_starting') };
    if (status === 'playing') {
      if (readers <= 0) return { cls: 'playing', text: t('stream_running_no_viewers') };
      const clients = viewerClients(stream);
      const ipsText = viewerIpsText(viewerIps(clients));
      return {
        cls: 'playing',
        text: t('stream_running_viewers', { readers: rtxt }) + (ipsText ? ` · ${ipsText}` : ''),
        title: clients.length ? viewerTitle(clients) : '',
      };
    }
    if (status === 'error') return { cls: 'error', text: t('stream_error', { msg: (stream && (stream.last_error || stream.detail)) || t('stream_unknown') }) };
    return { cls: '', text: t('stream_stopped') };
  }

  function updateSitesDynamic() {
    const st = S.status;
    if (!st) return;
    (st.sites || []).forEach((s) => {
      const card = document.querySelector(`.site-card[data-site-id="${CSS.escape(s.id)}"]`);
      if (!card) return;
      const stream = s.stream || {};
      const rt = s.runtime || {};
      const url = rtspUrl(s.path);
      const urlEl = $('.js-site-url', card);
      if (urlEl) urlEl.textContent = url;
      const copyBtn = $('[data-copy-text]', card);
      if (copyBtn) copyBtn.dataset.copyText = url;

      const line = siteStreamLine(stream, !!s.enabled);
      const lineEl = $('.js-stream-line', card);
      if (lineEl) {
        lineEl.className = 'stream-line js-stream-line ' + line.cls;
        $('.js-stream-text', lineEl).textContent = line.text;
        lineEl.title = line.title || '';
      }
      const stopBtn = $('[data-action="stop"]', card);
      if (stopBtn) stopBtn.hidden = !(s.enabled && stream.status && !['idle', 'disabled'].includes(stream.status));
      const skipBtn = $('[data-action="skip"]', card);
      if (skipBtn) skipBtn.hidden = !(s.enabled && stream.status && !['idle', 'disabled', 'stopped', 'error'].includes(stream.status));

      const nowEl = $('.js-site-now', card);
      const bar = $('.js-site-bar', card);
      const posEl = $('.js-site-pos', card);
      const durEl = $('.js-site-dur', card);
      const cur = (stream.current && !stream.current.system) ? stream.current : null;
      if (cur) {
        const dur = Number(cur.duration) || 0;
        const pos = Math.min(dur || 0, Number(cur.position) || 0);
        nowEl.textContent = cur.title || '–';
        nowEl.classList.remove('empty');
        bar.style.width = (dur > 0 ? Math.min(100, (pos / dur) * 100) : 0) + '%';
        bar.classList.toggle('active', false);
        posEl.textContent = fmtDur(pos);
        durEl.textContent = fmtDur(dur);
      } else {
        let text = t('site_no_active');
        let phase = null;
        const waiting = !!(stream.current && stream.current.system);
        if (!s.enabled) text = t('site_disabled');
        else if (stream.prefetch) { text = prefetchText(stream.prefetch); phase = prefetchPhase(stream.prefetch); }
        else if (waiting) { text = trBackend(stream.current.title) || t('site_waiting_next'); phase = 'loading'; }
        else if (stream.detail) { text = trBackend(stream.detail); phase = stepPhase(stream.detail, 'processing'); }
        else if (stream.status === 'error' && stream.last_error) text = t('stream_error', { msg: stream.last_error });
        else if (stream.status === 'idle') text = t('site_no_viewers');
        if (phase && s.enabled) nowEl.innerHTML = phaseIcon(phase) + `<span>${esc(text)}</span>`;
        else nowEl.textContent = text;
        nowEl.classList.add('empty');
        bar.style.width = '0%';
        bar.classList.toggle('active', (!!stream.prefetch || waiting) && stream.status !== 'idle' && stream.status !== 'disabled');
        posEl.textContent = '0:00';
        durEl.textContent = '0:00';
      }

      const parts = [];
      parts.push(t('parts_history', { n: rt.history_count ?? 0 }));
      parts.push(t('parts_list_page', { n: rt.next_page ?? 1 }));
      parts.push(t('parts_queued', { n: rt.queued ?? 0 }));
      if (rt.failed_count) parts.push(t('parts_failed', { n: rt.failed_count }));
      if (rt.last_refresh_age !== null && rt.last_refresh_age !== undefined) parts.push(t('parts_list_loaded', { n: rt.last_refresh_age }));
      const pl = s.preload || {};
      if (pl.enabled && ((pl.ready || 0) > 0 || (pl.preparing || 0) > 0)) {
        let ptxt = t('parts_preload', { n: pl.ready || 0 });
        if (pl.preparing) {
          const pr = pl.progress;
          ptxt += t('parts_preload_loading', { pct: pr && pr.pct !== null && pr.pct !== undefined ? ' ' + pr.pct + ' %' : ' …' });
        }
        parts.push(ptxt);
      }
      let html = esc(parts.join(' · '));
      if (rt.last_error && stream.status !== 'error') html += `<br><span class="err">${esc(rt.last_error)}</span>`;
      $('.js-runtime', card).innerHTML = html;
    });
  }

  async function saveSite(id, patch, okMessage) {
    try {
      await api('/api/sites/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify(patch) });
      if (okMessage) toast(okMessage);
      S.lastSitesSig = '';
      await refreshStatus();
    } catch (e) {
      toast(e.message, true);
      await refreshStatus();
    }
  }

  async function onSitesClick(e) {
    const copyBtn = e.target.closest('[data-copy-text]');
    if (copyBtn) { copyText(copyBtn.dataset.copyText); return; }
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const card = btn.closest('[data-site-id]');
    if (!card) return;
    const id = card.dataset.siteId;
    const site = (S.status.sites || []).find((s) => s.id === id);
    if (!site) return;
    const action = btn.dataset.action;
    if (action === 'edit') { openEditModal(site); return; }
    if (action === 'test') { await testSite(site); return; }
    if (action === 'delete') {
      if (!window.confirm(t('confirm_delete', { name: site.name }))) return;
      try {
        await api('/api/sites/' + encodeURIComponent(id), { method: 'DELETE' });
        toast(t('toast_site_deleted', { name: site.name }));
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'move-up' || action === 'move-down') {
      const dir = action === 'move-up' ? 'up' : 'down';
      try {
        await api(`/api/sites/${encodeURIComponent(id)}/move?direction=${dir}`, { method: 'POST' });
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'refresh') {
      try {
        await api(`/api/sites/${encodeURIComponent(id)}/refresh`, { method: 'POST' });
        toast(t('toast_list_reloaded', { name: site.name }));
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'stop') {
      try {
        await api('/api/streams/' + encodeURIComponent(site.path) + '/stop', { method: 'POST' });
        toast(t('toast_stream_stopped', { name: site.name }));
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'skip') {
      try {
        await api('/api/streams/' + encodeURIComponent(site.path) + '/skip', { method: 'POST' });
        toast(t('toast_skip_site', { name: site.name }));
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
    }
  }

  async function onSitesChange(e) {
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const card = el.closest('[data-site-id]');
    if (!card) return;
    const id = card.dataset.siteId;
    const kind = el.dataset.change;
    if (kind === 'enabled') {
      await saveSite(id, { enabled: el.checked }, el.checked ? t('toast_site_enabled') : t('toast_site_disabled'));
    } else if (kind === 'sort') {
      await saveSite(id, { sort: el.value }, t('toast_sort_saved'));
    }
  }

  // ------------------------------------------------------------------ Settings
  function populateSettings() {
    const settings = (S.status && S.status.settings) || {};
    const qualities = (S.presets && S.presets.qualities) || [];
    const sel = $('#set-quality');
    sel.innerHTML = qualities.map((q) => `<option value="${esc(q.value)}" ${q.value === settings.video_quality ? 'selected' : ''}>${esc(t('quality_' + q.value) === 'quality_' + q.value ? q.label : t('quality_' + q.value))}</option>`).join('');
    $('#set-refresh').value = settings.refresh_interval_minutes ?? 10;
    $('#set-history').value = settings.history_size ?? 150;
    $('#set-max-videos').value = settings.max_videos_per_site ?? 0;
    $('#set-min-duration').value = settings.min_video_minutes ?? 0;
    $('#set-max-duration').value = settings.max_video_minutes ?? 0;
    $('#set-videos-before-switch').value = settings.videos_before_site_switch ?? 3;
    $('#set-audio-sync').value = settings.audio_sync_seconds ?? 0;
    $('#set-loudness-offset').value = settings.loudness_offset_db ?? 0;
    $('#set-preload-count').value = settings.preload_count ?? 2;
    $('#set-download-limit').value = settings.download_limit_mbps ?? 0;
    $('#set-ondemand-min').value = settings.ondemand_minutes ?? 5;
    $('#set-reencode').checked = settings.reencode_fallback !== false;
    const shortGop = $('#set-short-gop');
    if (shortGop) shortGop.checked = !!settings.short_gop_hls;
    const hlsLow = $('#set-hls-lowlatency');
    if (hlsLow) hlsLow.checked = !!settings.hls_low_latency;
    $('#set-port').textContent = settings.rtsp_port ?? 8554;
  }

  async function onSettingsSubmit(e) {
    e.preventDefault();
    const body = {
      video_quality: $('#set-quality').value,
      refresh_interval_minutes: Math.max(10, Math.min(1440, Math.round((parseInt($('#set-refresh').value, 10) || 10) / 10) * 10)),
      history_size: parseInt($('#set-history').value, 10) || 0,
      max_videos_per_site: Math.max(0, Math.min(5000, parseInt($('#set-max-videos').value, 10) || 0)),
      min_video_minutes: Math.max(0, Math.min(600, parseInt($('#set-min-duration').value, 10) || 0)),
      max_video_minutes: Math.max(0, Math.min(600, parseInt($('#set-max-duration').value, 10) || 0)),
      videos_before_site_switch: Math.max(1, Math.min(999, parseInt($('#set-videos-before-switch').value, 10) || 3)),
      audio_sync_seconds: Math.max(-10, Math.min(10, Math.round((parseFloat($('#set-audio-sync').value) || 0) * 10) / 10)),
      loudness_offset_db: Math.max(-20, Math.min(20, Math.round((parseFloat($('#set-loudness-offset').value) || 0) * 2) / 2)),
      preload_count: Math.max(0, Math.min(20, parseInt($('#set-preload-count').value, 10) || 0)),
      download_limit_mbps: Math.max(0, Math.min(10000, Math.round((parseInt($('#set-download-limit').value, 10) || 0) / 10) * 10)),
      ondemand_minutes: Math.max(5, Math.min(1440, Math.round((parseInt($('#set-ondemand-min').value, 10) || 5) / 5) * 5)),
      reencode_fallback: $('#set-reencode').checked,
      short_gop_hls: !!($('#set-short-gop') && $('#set-short-gop').checked),
      hls_low_latency: !!($('#set-hls-lowlatency') && $('#set-hls-lowlatency').checked),
    };
    try {
      const res = await api('/api/settings', { method: 'PUT', body: JSON.stringify(body) });
      toast(t('settings_saved'));
      if (S.status) S.status.settings = res.settings;
      S.settingsPopulated = false;
      await refreshStatus();
    } catch (err) { toast(err.message, true); }
  }

  // ------------------------------------------------------------------ Logs
  function renderLogs(logs) {
    const view = $('#logs-view');
    const sig = logs.map((l) => l.ts + l.level + l.msg).join('|');
    if (sig === S.logsSig) return;
    S.logsSig = sig;
    const nearBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 40;
    if (!logs.length) {
      view.innerHTML = `<span class="log-empty">${esc(t('logs_empty'))}</span>`;
    } else {
      view.innerHTML = logs.map((l) => `<span class="log-line ${esc(l.level)}"><span class="lt">${esc(l.time)}</span>  ${esc(l.level.padEnd(7))} ${esc(l.msg)}</span>`).join('');
    }
    if (nearBottom) view.scrollTop = view.scrollHeight;
  }

  async function loadLogs(quiet = false) {
    try {
      const res = await api('/api/logs?limit=250&level=' + encodeURIComponent(S.logLevel));
      renderLogs(res.logs || []);
    } catch (e) {
      if (!quiet) $('#logs-view').textContent = t('logs_failed') + e.message;
    }
  }

  // ------------------------------------------------------------------ Modal: Ergebnis
  let modalTitlePrev = null;
  function openResultModal(title, result) {
    S.modal = { mode: 'result', title, result };
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
  }

  async function testSite(site) {
    openResultModal(t('test_title', { name: site.name }), { ok: false, items: [], error: t('test_testing') });
    try {
      const res = await api('/api/sites/test', { method: 'POST', body: JSON.stringify(site) });
      if (S.modal && S.modal.mode === 'result') { S.modal.result = res; renderModal(); }
    } catch (e) {
      if (S.modal && S.modal.mode === 'result') { S.modal.result = { ok: false, items: [], error: e.message }; renderModal(); }
    }
  }

  function renderTestResult(r) {
    if (!r) return '';
    const parts = [];
    if (r.pending) {
      parts.push(`<div class="test-head"><span class="badge amber">${esc(t('test_running_badge'))}</span></div>`);
    } else if (r.ok) {
      parts.push(`<div class="test-head"><span class="badge green">${esc(t('test_success'))}</span>${r.total ? `<span class="meta">${esc(t('test_page_count', { n: r.total }))}</span>` : ''}</div>`);
    } else if (r.resolve_error && r.items && r.items.length) {
      parts.push(`<div class="test-head"><span class="badge amber">${esc(t('test_list_ok'))}</span><span class="meta">${esc(t('test_page_count', { n: r.total || r.items.length }))}</span></div>`);
    } else {
      parts.push(`<div class="test-head"><span class="badge red">${esc(t('test_failed'))}</span></div>`);
    }
    if (r.error) parts.push(`<div class="test-err">${esc(r.error)}</div>`);
    if (r.resolve_error) parts.push(`<div class="test-err">${esc(t('video_url', { msg: r.resolve_error }))}</div>`);
    if (r.resolved) {
      parts.push(`<div><span class="label">${esc(t('first_video_url', { label: r.resolved.label || r.resolved.mode }))}</span><div class="test-url">${esc(r.resolved.url)}</div>${r.resolved.mode === 'ytdlp' ? `<div class="meta">yt-dlp · ${esc(t('format_label'))}: ${esc(r.resolved.format || t('standard'))}${r.resolved.impersonate ? esc(t('impersonation_on')) : ''}</div>` : ''}</div>`);
    }
    if (r.items && r.items.length) {
      parts.push(`<ol class="test-list">${r.items.slice(0, 8).map((it) => `<li>${esc(it.title)}${it.duration ? `<span class="t-dur">${esc(it.duration)}</span>` : ''}</li>`).join('')}</ol>`);
    }
    return parts.join('');
  }

  // ------------------------------------------------------------------ Modal: Formular
  function adapterOptionsHtml(selected) {
    const order = (S.presets && S.presets.adapter_order) || ['html', 'ytdlp'];
    return order.map((k) => {
      const info = S.presets.adapters[k] || { label: k };
      return `<option value="${esc(k)}" ${k === selected ? 'selected' : ''}>${esc(info.label)}</option>`;
    }).join('');
  }

  function ensureConfigShape(m) {
    if (!m.config || typeof m.config !== 'object') m.config = {};
    if (m.adapter === 'html' || m.adapter === 'ytdlp') {
      if (!Array.isArray(m.config.sorts)) m.config.sorts = [];
    }
    if (m.adapter === 'html') {
      if (!Array.isArray(m.config.patterns)) m.config.patterns = [];
      if (!m.config.resolve_type) m.config.resolve_type = 'regex';
    }
  }

  function applyHtmlTemplate(m, key) {
    const tpl = S.presets && S.presets.html_templates && S.presets.html_templates[key];
    if (!tpl) return;
    m.templateKey = key;
    m.config = deepCopy(tpl.config);
    m.sortIndex = 0;
    m.testResult = null;
    ensureConfigShape(m);
  }

  function newModalState(existing) {
    if (existing) {
      const m = {
        mode: 'edit', siteId: existing.id, name: existing.name || '', slug: existing.slug || '',
        adapter: existing.adapter, base_url: existing.base_url || '', enabled: !!existing.enabled,
        sort: existing.sort || '', count_before_switch: existing.count_before_switch ?? 3,
        config: deepCopy(existing.config || {}), testResult: null, templateKey: 'custom', sortIndex: 0,
      };
      ensureConfigShape(m);
      const sorts = m.config.sorts || [];
      const idx = sorts.findIndex((s) => s.key === m.sort);
      m.sortIndex = idx >= 0 ? idx : 0;
      return m;
    }
    const presets = S.presets || {};
    const order = presets.adapter_order || ['html', 'ytdlp'];
    const adapter = order[0] || 'html';
    const info = (presets.adapters || {})[adapter] || {};
    const m = {
      mode: 'add', siteId: null, name: '', slug: '', adapter,
      base_url: info.builtin ? (info.base_url || '') : '',
      enabled: true, sort: info.builtin ? (info.default_sort || '') : '',
      count_before_switch: 3, config: {}, testResult: null,
      templateKey: 'wptube', sortIndex: 0,
    };
    if (adapter === 'html') {
      applyHtmlTemplate(m, 'wptube');
    } else if (adapter === 'ytdlp') {
      m.config = {
        sorts: [{ key: 'default', label: t('form_sort_default'), url: '{base}/page/{page}/', first_url: '{base}/' }],
        format: '', impersonate: '',
      };
      m.sortIndex = 0;
    }
    ensureConfigShape(m);
    return m;
  }

  function openEditModal(site) {
    S.modal = newModalState(site);
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
  }

  function openAddModal() {
    S.modal = newModalState(null);
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    const nameInput = $('[data-mfield="name"]');
    if (nameInput) nameInput.focus();
  }

  function closeModal() {
    S.modal = null;
    $('#modal-root').classList.add('hidden');
    document.body.style.overflow = '';
  }

  function mField(label, inputHtml, small) {
    return `<label class="field"><span>${label}</span>${inputHtml}${small ? `<small>${small}</small>` : ''}</label>`;
  }

  function sortRowsHtml(m) {
    const sorts = m.config.sorts || [];
    return sorts.map((s, i) => `
      <div class="row-card">
        <div class="row-top">
          <input class="grow" data-sort-index="${i}" data-sort-field="label" placeholder="${esc(t('field_sort_label'))}" value="${esc(s.label || '')}">
          <input class="w-key" data-sort-index="${i}" data-sort-field="key" placeholder="key" title="${esc(t('field_sort_key_title'))}" value="${esc(s.key || '')}">
          <button class="icon-btn row-remove" type="button" data-maction="remove-sort" data-index="${i}" title="${esc(t('remove_sort'))}" ${sorts.length <= 1 ? 'disabled' : ''}>✕</button>
        </div>
        <input data-sort-index="${i}" data-sort-field="url" placeholder="${esc(t('field_sort_url_ph'))}" value="${esc(s.url || '')}">
        <input data-sort-index="${i}" data-sort-field="first_url" placeholder="${esc(t('field_sort_first_ph'))}" value="${esc(s.first_url || '')}">
      </div>`).join('');
  }

  function patternRowsHtml(m) {
    const pats = m.config.patterns || [];
    if (!pats.length) return `<div class="muted" style="font-size:.8rem">${esc(t('form_patterns_empty'))}</div>`;
    return pats.map((p, i) => `
      <div class="row-card">
        <div class="row-top">
          <input class="grow" data-pattern-index="${i}" data-pattern-field="label" placeholder="${esc(t('pattern_label_ph'))}" value="${esc(p.label || '')}">
          <select class="w-q" data-pattern-index="${i}" data-pattern-field="quality">
            <option value="high" ${p.quality !== 'low' ? 'selected' : ''}>${esc(t('quality_high'))}</option>
            <option value="low" ${p.quality === 'low' ? 'selected' : ''}>${esc(t('quality_low'))}</option>
          </select>
          <button class="icon-btn row-remove" type="button" data-maction="remove-pattern" data-index="${i}" title="${esc(t('remove_pattern'))}">✕</button>
        </div>
        <textarea data-pattern-index="${i}" data-pattern-field="regex" placeholder="${esc(t('pattern_regex_ph'))}">${esc(p.regex || '')}</textarea>
      </div>`).join('');
  }

  function modalFormHtml(m) {
    ensureConfigShape(m);
    const conf = m.config;
    const adapterInfo = (S.presets && S.presets.adapters && S.presets.adapters[m.adapter]) || {};
    const isBuiltin = !!adapterInfo.builtin;
    let sortField;
    if (isBuiltin) {
      const opts = (adapterInfo.sorts || []).map((s) => `<option value="${esc(s.key)}" ${s.key === m.sort ? 'selected' : ''}>${esc(trLabel(s.label))}</option>`).join('');
      sortField = mField(t('form_sort_title'), `<select data-mfield="sort">${opts}</select>`);
    } else {
      const sorts = conf.sorts || [];
      const opts = sorts.map((s, i) => `<option value="${i}" ${i === m.sortIndex ? 'selected' : ''}>${esc(s.label || s.key || (t('form_sort_title') + ' ' + (i + 1)))}</option>`).join('');
      sortField = mField(t('form_sort_title'), `<select data-mfield="sortIndex">${opts}</select>`);
    }

    let adapterFields = '';
    if (isBuiltin) {
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head"><div>
            <h4>${esc(adapterInfo.label || m.adapter)}</h4>
            <div class="sub">${esc(LANG === 'en' ? (ADAPTER_DESC_EN[m.adapter] || adapterInfo.description || '') : (adapterInfo.description || ''))}</div>
          </div></div>
          <div class="sub">${esc(t('adapter_note'))}</div>
        </div>`;
    } else if (m.adapter === 'html') {
      const tpls = (S.presets && S.presets.html_templates) || {};
      const tplOpts = [`<option value="custom">${esc(t('form_custom_config'))}</option>`]
        .concat(Object.entries(tpls).map(([k, tpl]) => `<option value="${esc(k)}" ${m.templateKey === k ? 'selected' : ''}>${esc(tpl.title)}</option>`)).join('');
      const rt = conf.resolve_type === 'ytdlp' ? 'ytdlp' : 'regex';
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head"><div><h4>${esc(t('form_template'))}</h4><div class="sub">${esc(t('form_template_help'))}</div></div></div>
          <div class="template-row"><select data-mfield="templateKey">${tplOpts}</select></div>
        </div>
        <div class="subcard">
          <div class="subcard-head">
            <div><h4>${esc(t('form_sorts_title'))}</h4><div class="sub">${esc(t('form_sorts_help'))}</div></div>
            <button class="btn btn-small" type="button" data-maction="add-sort">${esc(t('btn_add_sort'))}</button>
          </div>
          <div class="rows">${sortRowsHtml(m)}</div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>${esc(t('form_items_title'))}</h4></div></div>
          <div class="form-row">
            ${mField(t('field_item_selector'), `<input data-mfield="item_selector" value="${esc(conf.item_selector || '')}" placeholder="div.video-block">`)}
            ${mField(t('field_link_selector'), `<input data-mfield="link_selector" value="${esc(conf.link_selector || '')}" placeholder="a.thumb">`)}
            ${mField(t('field_link_attr'), `<input data-mfield="link_attr" value="${esc(conf.link_attr || 'href')}" placeholder="href">`)}
            ${mField(t('field_title_selector'), `<input data-mfield="title_selector" value="${esc(conf.title_selector || '')}" placeholder="span.title">`)}
            ${mField(t('field_duration_selector'), `<input data-mfield="duration_selector" value="${esc(conf.duration_selector || '')}" placeholder="span.duration">`)}
          </div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>${esc(t('form_resolve_title'))}</h4><div class="sub">${esc(t('form_resolve_help'))}</div></div></div>
          <div class="radio-row">
            <label><input type="radio" name="resolve_type" value="regex" data-mradio="resolve_type" ${rt === 'regex' ? 'checked' : ''}> ${esc(t('radio_regex'))}</label>
            <label><input type="radio" name="resolve_type" value="ytdlp" data-mradio="resolve_type" ${rt === 'ytdlp' ? 'checked' : ''}> ${esc(t('radio_ytdlp'))}</label>
          </div>
          ${rt === 'regex' ? `
            <div class="subcard-head" style="margin-top:4px">
              <div class="sub">${esc(t('form_patterns_help'))}</div>
              <button class="btn btn-small" type="button" data-maction="add-pattern">${esc(t('btn_add_pattern'))}</button>
            </div>
            <div class="rows">${patternRowsHtml(m)}</div>` : `
            <div class="form-row">
              ${mField(t('form_ytdlp_format'), `<input data-mfield="ytdlp_format" value="${esc(conf.ytdlp_format || '')}" placeholder="${esc(t('placeholder_ytdlp_format'))}">`, esc(t('form_ytdlp_format_help')))}
            </div>
            <label class="check"><input type="checkbox" data-mfield="ytdlp_impersonate" ${conf.ytdlp_impersonate ? 'checked' : ''}> <span>${esc(t('form_impersonation'))}</span></label>`}
        </div>`;
    } else if (m.adapter === 'ytdlp') {
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head">
            <div><h4>${esc(t('form_sorts_title'))}</h4><div class="sub">${esc(t('form_ytdlp_sorts_help'))}</div></div>
            <button class="btn btn-small" type="button" data-maction="add-sort">${esc(t('btn_add_sort'))}</button>
          </div>
          <div class="rows">${sortRowsHtml(m)}</div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>yt-dlp</h4></div></div>
          <div class="form-row">
            ${mField(t('form_format'), `<input data-mfield="format" value="${esc(conf.format || '')}" placeholder="${esc(t('form_format_ph'))}">`, esc(t('form_ytdlp_format_help')))}
          </div>
          <label class="check"><input type="checkbox" data-mfield="impersonate" ${conf.impersonate ? 'checked' : ''}> <span>${esc(t('form_impersonation'))}</span></label>
        </div>`;
    }

    const basePlaceholder = isBuiltin ? (adapterInfo.base_url || 'https://…') : 'https://example.com';
    const baseHelp = isBuiltin ? t('form_base_help_builtin') : t('form_base_help_other');
    return `
      <div class="form-row">
        ${mField(t('form_name'), `<input data-mfield="name" value="${esc(m.name || '')}" placeholder="${esc(t('form_name_ph'))}" maxlength="80">`)}
        ${mField(t('form_slug'), `<input data-mfield="slug" value="${esc(m.slug || '')}" placeholder="${esc(t('form_slug_ph'))}" maxlength="31">`, t('form_slug_help', { slug: esc(`site-${m.slug || '…'}`) }))}
      </div>
      <div class="form-row">
        ${mField(t('form_adapter'), `<select data-mfield="adapter">${adapterOptionsHtml(m.adapter)}</select>`)}
        ${mField(t('form_base_url'), `<input data-mfield="base_url" value="${esc(m.base_url || '')}" placeholder="${basePlaceholder}">`, baseHelp)}
      </div>
      <div class="form-row">
        ${sortField}
        <div class="field"><span>${esc(t('form_active'))}</span><label class="check" style="padding-top:6px"><input type="checkbox" data-mfield="enabled" ${m.enabled ? 'checked' : ''}> <span>${t('form_active_check')}</span></label></div>
      </div>
      ${adapterFields}
      <div class="test-box ${m.testResult ? 'show' : ''}">${renderTestResult(m.testResult)}</div>`;
  }

  function renderModal() {
    const m = S.modal;
    if (!m) return;
    const root = $('#modal-root');
    const titleEl = $('#modal-title');
    const bodyEl = $('#modal-body');
    const testBtn = $('#modal-test');
    const saveBtn = $('#modal-save');
    const scrollTop = bodyEl.scrollTop;
    if (m.mode === 'result') {
      titleEl.textContent = m.title || t('modal_test');
      bodyEl.innerHTML = `<div class="test-box show" style="max-height:none">${renderTestResult(m.result)}</div>`;
      testBtn.classList.add('hidden');
      saveBtn.textContent = t('btn_close');
      saveBtn.dataset.mode = 'result';
    } else {
      titleEl.textContent = m.mode === 'edit' ? t('modal_edit_title') : t('modal_add_title');
      bodyEl.innerHTML = modalFormHtml(m);
      testBtn.classList.remove('hidden');
      testBtn.textContent = t('modal_test');
      saveBtn.textContent = m.mode === 'edit' ? t('btn_save') : t('btn_create');
      saveBtn.dataset.mode = 'form';
    }
    bodyEl.scrollTop = scrollTop;
    root.classList.remove('hidden');
  }

  function onAdapterChange(m, newAdapter) {
    if (m.adapter === newAdapter) return;
    m.adapter = newAdapter;
    m.testResult = null;
    const adapters = (S.presets && S.presets.adapters) || {};
    const info = adapters[newAdapter] || {};
    const builtinBases = Object.values(adapters).filter((a) => a && a.builtin).map((a) => a.base_url);
    if (info.builtin) {
      m.config = {};
      m.base_url = info.base_url || '';
      m.sort = info.default_sort || ((info.sorts && info.sorts[0] && info.sorts[0].key) || '');
      m.templateKey = 'custom';
    } else if (newAdapter === 'html') {
      if (!m.base_url || builtinBases.includes(m.base_url)) m.base_url = '';
      applyHtmlTemplate(m, 'wptube');
    } else if (newAdapter === 'ytdlp') {
      if (builtinBases.includes(m.base_url)) m.base_url = '';
      m.config = {
        sorts: [{ key: 'default', label: t('form_sort_default'), url: '{base}/page/{page}/', first_url: '{base}/' }],
        format: '', impersonate: '',
      };
      m.sortIndex = 0;
    }
    ensureConfigShape(m);
    renderModal();
  }

  function collectDraft(m) {
    ensureConfigShape(m);
    const config = deepCopy(m.config || {});
    let sort = m.sort;
    if (m.adapter === 'html' || m.adapter === 'ytdlp') {
      const sorts = config.sorts || [];
      const idx = Math.max(0, Math.min(parseInt(m.sortIndex, 10) || 0, Math.max(0, sorts.length - 1)));
      sort = (sorts[idx] && sorts[idx].key) || '';
    }
    return {
      name: String(m.name || '').trim(),
      slug: String(m.slug || '').trim(),
      adapter: m.adapter,
      base_url: String(m.base_url || '').trim(),
      enabled: !!m.enabled,
      sort,
      config,
    };
  }

  function handleModalFieldEvent(e) {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const t = e.target;
    if (t.dataset.mfield) {
      const f = t.dataset.mfield;
      if (f === 'adapter') {
        if (e.type === 'change') onAdapterChange(m, t.value);
        return;
      }
      if (f === 'templateKey') {
        if (e.type === 'change' && t.value !== 'custom') {
          applyHtmlTemplate(m, t.value);
          renderModal();
        } else if (e.type === 'change') {
          m.templateKey = 'custom';
        }
        return;
      }
      if (f === 'enabled') { m.enabled = t.checked; return; }
      if (f === 'ytdlp_impersonate') { m.config.ytdlp_impersonate = t.checked; return; }
      if (f === 'impersonate') { m.config.impersonate = t.checked ? 'chrome' : ''; return; }
      if (f === 'sortIndex') { if (e.type === 'change') m.sortIndex = parseInt(t.value, 10) || 0; return; }
      if (f === 'sort') { if (e.type === 'change') m.sort = t.value; return; }
      if (['item_selector', 'link_selector', 'link_attr', 'title_selector', 'duration_selector', 'ytdlp_format', 'format'].includes(f)) {
        m.config[f] = t.value;
        return;
      }
      m[f] = t.value;
      return;
    }
    if (t.dataset.mradio) {
      if (e.type === 'change' && t.checked) {
        m.config[t.dataset.mradio] = t.value;
        m.testResult = null;
        renderModal();
      }
      return;
    }
    if (t.dataset.sortIndex !== undefined) {
      const i = parseInt(t.dataset.sortIndex, 10);
      const f = t.dataset.sortField;
      ensureConfigShape(m);
      if (m.config.sorts[i]) m.config.sorts[i][f] = t.value;
      return;
    }
    if (t.dataset.patternIndex !== undefined) {
      const i = parseInt(t.dataset.patternIndex, 10);
      const f = t.dataset.patternField;
      if (m.config.patterns && m.config.patterns[i]) m.config.patterns[i][f] = t.value;
    }
  }

  function handleModalClick(e) {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const b = e.target.closest('[data-maction]');
    if (!b) return;
    ensureConfigShape(m);
    const act = b.dataset.maction;
    if (act === 'add-sort') {
      const sorts = m.config.sorts;
      let n = sorts.length + 1;
      let key;
      do { key = `sort-${n++}`; } while (sorts.some((s) => s.key === key));
      sorts.push({ key, label: t('modal_new_sort_label'), url: '{base}/page/{page}/', first_url: '' });
      m.testResult = null;
      renderModal();
    } else if (act === 'remove-sort') {
      const i = parseInt(b.dataset.index, 10);
      if (m.config.sorts.length > 1) {
        m.config.sorts.splice(i, 1);
        if (m.sortIndex >= m.config.sorts.length) m.sortIndex = Math.max(0, m.config.sorts.length - 1);
        if (m.sortIndex > i) m.sortIndex -= 1;
        m.testResult = null;
        renderModal();
      }
    } else if (act === 'add-pattern') {
      m.config.patterns.push({ label: t('modal_new_pattern_label', { n: m.config.patterns.length + 1 }), quality: 'high', regex: '' });
      m.testResult = null;
      renderModal();
    } else if (act === 'remove-pattern') {
      m.config.patterns.splice(parseInt(b.dataset.index, 10), 1);
      m.testResult = null;
      renderModal();
    }
  }

  async function runModalTest() {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const btn = $('#modal-test');
    btn.disabled = true;
    btn.textContent = t('test_testing');
    const draft = collectDraft(m);
    let result;
    try {
      result = await api('/api/sites/test', { method: 'POST', body: JSON.stringify(draft) });
    } catch (e) {
      result = { ok: false, error: e.message, items: [] };
    }
    if (S.modal === m) {
      m.testResult = result;
      renderModal();
      const box = $('.test-box', $('#modal-body'));
      if (box) box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
    btn.disabled = false;
    btn.textContent = t('modal_test');
  }

  async function saveModal() {
    const m = S.modal;
    if (!m) return;
    if (m.mode === 'result') { closeModal(); return; }
    const draft = collectDraft(m);
    if (!draft.name) { toast(t('toast_please_name'), true); $('[data-mfield="name"]')?.focus(); return; }
    if (draft.base_url && !/^https?:\/\//i.test(draft.base_url)) {
      toast(t('toast_base_url_invalid'), true); return;
    }
    const btn = $('#modal-save');
    btn.disabled = true;
    try {
      if (m.mode === 'edit') {
        await api('/api/sites/' + encodeURIComponent(m.siteId), { method: 'PUT', body: JSON.stringify(draft) });
        toast(t('toast_site_saved'));
      } else {
        await api('/api/sites', { method: 'POST', body: JSON.stringify(draft) });
        toast(t('toast_site_created'));
      }
      closeModal();
      S.lastSitesSig = '';
      await refreshStatus();
    } catch (e) {
      toast(e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------ Verdrahtung
  function wire() {
    $('#btn-toggle-sites').addEventListener('click', () => {
      S.sitesCollapsed = !S.sitesCollapsed;
      updateSitesToggle(true);
    });
    $('#btn-toggle-logs').addEventListener('click', () => {
      S.logsCollapsed = !S.logsCollapsed;
      updateLogsToggle(true);
      if (!S.logsCollapsed) loadLogs(true);
    });
    $('#btn-toggle-settings').addEventListener('click', () => {
      S.settingsCollapsed = !S.settingsCollapsed;
      updateSettingsToggle(true);
    });
    $('#btn-add-site').addEventListener('click', openAddModal);
    $('#sites-list').addEventListener('click', onSitesClick);
    $('#sites-list').addEventListener('change', onSitesChange);
    $('#settings-form').addEventListener('submit', onSettingsSubmit);
    $('#btn-clear-history').addEventListener('click', async () => {
      const btn = $('#btn-clear-history');
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        await api('/api/history/clear', { method: 'POST' });
        toast(t('toast_history_cleared'));
        await refreshStatus();
        refreshBurst();
      } catch (e) {
        toast(e.message, true);
      } finally {
        btn.disabled = false;
      }
    });
    async function playPlaylistItem(uid) {
      if (!uid) return;
      try {
        const res = await api('/api/mix/play-video', { method: 'POST', body: JSON.stringify({ uid }) });
        toast(t('toast_play_selected', { title: String(res.title || '').slice(0, 60) }));
        await refreshStatus();
        refreshBurst();
      } catch (err) { toast(err.message, true); }
    }
    async function skipPlaylistItem(uid) {
      if (!uid) return;
      try {
        const res = await api('/api/mix/skip-video', { method: 'POST', body: JSON.stringify({ uid }) });
        toast(t('toast_skip', { title: String(res.title || '').slice(0, 60) }));
        await refreshStatus();
        refreshBurst();
      } catch (err) { toast(err.message, true); }
    }
    const seekTrack = $('#mix-progress-track');
    if (seekTrack) {
      const ratioAt = (e) => {
        const rect = seekTrack.getBoundingClientRect();
        return Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
      };
      seekTrack.addEventListener('pointerdown', (e) => {
        if (!seekTrack.classList.contains('interactive') || S.seekBusy) return;
        const dur = mixSeekDuration();
        if (!(dur > 1)) return;
        e.preventDefault();
        const ratio = ratioAt(e);
        S.seekDrag = { pointerId: e.pointerId, duration: dur, ratio };
        seekTrack.classList.add('dragging');
        try { seekTrack.setPointerCapture(e.pointerId); } catch (_) {}
        mixSeekVisual(ratio, ratio * dur);
      });
      seekTrack.addEventListener('pointermove', (e) => {
        if (!S.seekDrag) return;
        const ratio = ratioAt(e);
        S.seekDrag.ratio = ratio;
        mixSeekVisual(ratio, ratio * S.seekDrag.duration);
      });
      const endSeekDrag = (e) => {
        if (!S.seekDrag) return;
        const drag = S.seekDrag;
        S.seekDrag = null;
        seekTrack.classList.remove('dragging');
        try { seekTrack.releasePointerCapture(drag.pointerId); } catch (_) {}
        if (e.type === 'pointercancel') return;
        submitMixSeek(drag.ratio * drag.duration);
      };
      seekTrack.addEventListener('pointerup', endSeekDrag);
      seekTrack.addEventListener('pointercancel', endSeekDrag);
      seekTrack.addEventListener('keydown', (e) => {
        if (!seekTrack.classList.contains('interactive') || S.seekBusy) return;
        const dur = mixSeekDuration();
        if (!(dur > 1)) return;
        const base = S.mixPos;
        const curPos = base ? Math.min(dur, base.posBase + (performance.now() - base.perfBase) / 1000) : 0;
        const step = e.shiftKey ? 30 : 10;
        let next = null;
        if (e.key === 'ArrowLeft') next = curPos - step;
        else if (e.key === 'ArrowRight') next = curPos + step;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = dur - 0.5;
        if (next === null) return;
        e.preventDefault();
        submitMixSeek(next);
      });
    }
    $('#mix-playlist').addEventListener('click', (e) => {
      const skipBtn = e.target.closest('.pl-skip');
      if (skipBtn) {
        skipPlaylistItem(skipBtn.dataset.skipUid);
        return;
      }
      const item = e.target.closest('.pl-item.is-selectable');
      if (!item) return;
      playPlaylistItem(item.dataset.playUid);
    });
    $('#mix-playlist').addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const item = e.target.closest('.pl-item.is-selectable');
      if (!item) return;
      e.preventDefault();
      playPlaylistItem(item.dataset.playUid);
    });
    $('#mix-mode-toggle').addEventListener('click', async (e) => {
      const btn = e.target.closest('.mode-btn');
      if (!btn || btn.disabled) return;
      const wantOnDemand = btn.dataset.mixMode !== 'live';
      const curOnDemand = !(S.status && S.status.settings && S.status.settings.mix_on_demand === false);
      if (wantOnDemand === curOnDemand) return;
      try {
        const res = await api('/api/settings', { method: 'PUT', body: JSON.stringify({ mix_on_demand: wantOnDemand }) });
        if (S.status) S.status.settings = res.settings;
        toast(t('toast_mode_saved', { mode: t(wantOnDemand ? 'mode_ondemand' : 'mode_live') }));
        S.settingsPopulated = false;
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
    });
    $('#mix-rotation-mode').addEventListener('click', async (e) => {
      const btn = e.target.closest('.mode-btn');
      if (!btn || btn.disabled) return;
      if (S.status && S.status.mix && S.status.mix.locked_site_id) return;
      const mode = btn.dataset.rotationMode === 'random' ? 'random' : 'order';
      if (S.status && S.status.settings && S.status.settings.site_rotation_mode === mode) return;
      try {
        const res = await api('/api/settings', { method: 'PUT', body: JSON.stringify({ site_rotation_mode: mode }) });
        if (S.status) S.status.settings = { ...(S.status.settings || {}), ...(res.settings || {}) };
        toast(t('rotation_mode_saved', { mode: t(mode === 'random' ? 'set_rotation_random' : 'set_rotation_order') }));
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
    });

    $('#btn-mix-next-video').addEventListener('click', async () => {
      try {
        await api('/api/mix/next-video', { method: 'POST' });
        toast(t('toast_next_video'));
        S.lastSitesSig = '';
        await refreshStatus();
        refreshBurst();
      } catch (e) { toast(e.message, true); }
    });
    $('#btn-mix-repeat-video').addEventListener('click', async () => {
      try {
        const current = !!(S.status && S.status.mix && S.status.mix.repeat);
        const res = await api('/api/mix/repeat', { method: 'POST', body: JSON.stringify({ enabled: !current }) });
        toast(res.enabled ? t('toast_repeat_on') : t('toast_repeat_off'));
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    $$('.lang-switch button').forEach((btn) => {
      btn.addEventListener('click', () => setLanguage(btn.dataset.lang));
    });
    $('#mix-lock-sites').addEventListener('click', async (e) => {
      const chip = e.target.closest('.lock-site-chip[data-lock-site]');
      if (!chip || chip.disabled) return;
      const mt = (S.status && S.status.mix) || {};
      const locked = mt.locked_site_id || '';
      const siteId = chip.dataset.lockSite;
      const sendId = (locked && locked === siteId) ? null : siteId;
      try {
        const res = await api('/api/mix/lock-site', { method: 'POST', body: JSON.stringify({ site_id: sendId }) });
        toast(sendId
          ? t('toast_lock_site', { site: res.locked_site_name || chip.textContent.trim() })
          : t('toast_unlock_site'));
        S.lastSitesSig = '';
        await refreshStatus();
        refreshBurst();
      } catch (err) { toast(err.message, true); }
    });
    document.addEventListener('click', (e) => {
      const t = e.target.closest('[data-copy-target]');
      if (t) {
        const el = document.getElementById(t.dataset.copyTarget);
        if (el) copyText(el.textContent.trim());
      }
    });

    $('#modal-root').addEventListener('click', (e) => {
      if (e.target.closest('[data-modal-close]') || e.target.classList.contains('modal-backdrop')) { closeModal(); return; }
      handleModalClick(e);
    });
    $('#modal-body').addEventListener('input', handleModalFieldEvent);
    $('#modal-body').addEventListener('change', handleModalFieldEvent);
    $('#modal-save').addEventListener('click', saveModal);
    $('#modal-test').addEventListener('click', runModalTest);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && S.modal) closeModal();
    });

    $('#btn-logs-refresh').addEventListener('click', () => { S.logsSig = ''; loadLogs(); });
    $('#log-level').addEventListener('change', (e) => { S.logLevel = e.target.value; S.logsSig = ''; loadLogs(); });
  }

  function applyStaticI18n() {
    document.documentElement.lang = LANG;
    $$('[data-i18n]').forEach((el) => { el.textContent = t(el.dataset.i18n); });
    $$('[data-i18n-title]').forEach((el) => { el.title = t(el.dataset.i18nTitle); });
    $$('[data-i18n-aria]').forEach((el) => { el.setAttribute('aria-label', t(el.dataset.i18nAria)); });
    $$('[data-i18n-tip]').forEach((el) => { el.dataset.tip = t(el.dataset.i18nTip); });
    $$('[data-i18n-placeholder]').forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
    $$('.lang-switch button').forEach((b) => b.classList.toggle('active', b.dataset.lang === LANG));
    const titleEl = $('#modal-title');
    if (titleEl && !S.modal) titleEl.textContent = t('modal_page');
  }

  function setLanguage(lang) {
    if (lang !== 'de' && lang !== 'en') return;
    LANG = lang;
    try { localStorage.setItem(LANG_KEY, LANG); } catch (e) { /* ignore */ }
    applyStaticI18n();
    updateSitesToggle(false);
    updateLogsToggle(false);
    updateSettingsToggle(false);
    if (S.presets) {
      S.settingsPopulated = false;
      populateSettings();
      S.settingsPopulated = true;
    }
    if (S.status) {
      S.lastSitesSig = '';
      renderTopbar();
      renderMix();
      renderSites();
      updateSitesDynamic();
    }
    if (S.modal) renderModal();
    S.logsSig = '';
    loadLogs(true);
  }

  async function init() {
    try {
      S.sitesCollapsed = localStorage.getItem('tube2rtsp_sites_collapsed') === '1';
      S.logsCollapsed = localStorage.getItem('tube2rtsp_logs_collapsed') === '1';
      S.settingsCollapsed = localStorage.getItem('tube2rtsp_settings_collapsed') === '1';
    } catch (e) {
      S.sitesCollapsed = false;
      S.logsCollapsed = false;
      S.settingsCollapsed = false;
    }
    wire();
    applyStaticI18n();
    updateSitesToggle(false);
    updateLogsToggle(false);
    updateSettingsToggle(false);
    try {
      S.presets = await api('/api/presets');
    } catch (e) {
      toast(t('presets_failed') + e.message, true);
    }
    await refreshStatus();
    await loadLogs();
    setInterval(refreshStatus, 1000);
    setInterval(tickMixProgress, 250);
    setInterval(() => { if (!document.hidden && !S.logsCollapsed) loadLogs(true); }, 6000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStatus(); });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
