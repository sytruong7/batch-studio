# Batch Studio release notes

## Beta 0.3.1 · 2026-12-29

### Highlights

- Count a program as failed when its log has errors, even if it exits normally.
- Follow the light or dark setting of your computer.
- Load nothing from the internet: the IBM Plex fonts are included.
- Refuse to be shown inside a page of another site.
- Start faster from the README, with a quick start near the top.

### Additional updates

- Skip or stop the dependents of a program with log errors, as the failure setting says; the headless run exits with 2.
- Stop counting R output such as "Error bars drawn" as an error.
- Rename the internal Python package; save generated run scripts again so dataset tracing keeps working.
- Keep a weekdays-only schedule off weekends in the Windows Task Scheduler command.
- Give schedules an optional end date, and ask before removing a schedule or cancelling a run.
- Keep Settings and Open study open on an error, and choose the study language in Settings from the list or the language buttons.
- Show errors and warnings on their own scale, with their counts, in the recent run trend.
- Use menus, run rows, issues and past runs from the keyboard.
- Return only logs and programs from the log and program addresses, accept only JSON posts, and send basic security headers.
- Remember the run options of each study, and take a missing study off the recent list.
- Find Python and Rscript more reliably on Windows; refuse a missing folder or a bad port on the command line.

## Beta 0.3 · 2026-12-26

### Highlights

- First public release of the R Shiny and Python editions.
- Run programs and open their logs or source directly from the Dependencies Graph and List.
- See elapsed time beside running programs in both dependency views.
- Play a short chime when a run started in this browser finishes.
- Open each copy's own sample folder first, and remember the last study separately for each copy.

### Additional updates

- Refuse requests from other sites on desktop and configured proxy deployments.
- Write working Windows run scripts when the SAS path contains spaces.
- Keep run records that are read while they are being saved, which Windows could report as damaged.
- Start Python and SAS programs from the R edition on Linux without R's own library folders, which could hide Python packages.
- Leave Python's compiled .pyc files out of the outputs listed in Python program logs.
- Document installation, data storage and troubleshooting for both editions.
- Add macOS and R 4.2.3 to CI and check the bundled engine on Python 3.9.

## Beta 0.2 · 2026-10-27

### Highlights

- Choose Dependency Order, Alphabetical or Modified + New from the Run Order icon menu.
- Spot NEW and MOD badges; select changed programs and their dependents with source-aware link icons.
- Jump from Log summary counts to the first matching actionable error, warning or note.
- Compare Errors, Warnings and Notes in recent-run trends with a legend and theme-aware blue notes.
- Read History cards without clipping; expand details individually or together and use friendly detail dates.
- Switch History between side-by-side and stacked views, or expand the workspace with synchronized controls.
- Search History runs and detail values with highlights, hit counts, navigation and first-match scrolling.
- Switch History between Current User and All Users, with submitter labels on shared-history cards.
- Download Log and History Excel workbooks with issue lines, native charts and table filter dropdowns.
- Save OS-specific run scripts to the study folder from the menu; reopen them to restore program selections.

### Additional updates

- Save batchsubmit.sh or batchsubmit.bat with overwrite confirmation and PROGRAM comments listing the selected run order.
- Open saved run scripts to restore selections and class chips, clear linked markers and report programs missing from the study.
- Retain server-verified run and schedule attribution, per-program NOTE counts and file-change history.
- Keep Modified + New in dependency order, rebuild dependent links and preserve selection when nothing changed.
- Record program file timestamps in both engines and detect new or modified files against each program's last executed run.
- Persist History disclosures through polling and remember the side-by-side layout choice.
- Use actionable Log summary drill-downs while keeping the viewer navigation counter aligned with the selected line.
- Record integer NOTE totals in every program row from both the R and Python engines; older missing totals remain gaps in trends.
- Export detailed ERROR, WARNING and NOTE lines, including continuations, alongside Log summary tables and charts.
- Export visible History runs and the selected run's facts and program table; freeze and filter the program-table header.
- Create browser Excel workbooks without dependencies, with native doughnut, stacked-bar and line charts.
- Apply Excel AutoFilter ranges and hidden filter names to tables while leaving Summary and Log fact sheets unfiltered.
- Override request-body identities at run and schedule HTTP routes; filter shared run history by exact user ID.
- Preserve schedule-owner attribution for internal scheduled runs and fall back to All Users if identity lookup fails.
- Exclude fixed labels and action buttons from History detail search, and reapply highlights after detail refreshes.

## Beta 0.1 · 2026-10-23

### Main features

- Run SAS, R and Python programs with separate language settings.
- Plan dependency-based run orders from source code and log evidence.
- View dependencies as searchable cards or an interactive graph.
- Track dataset reads, writes and generated RTF outputs.
- Run sequentially or in parallel groups with live progress and status.
- Inspect logs with error and warning counts, search and navigation.
- Summarize selected logs with charts, totals and recent-run trends.
- Export dependency PDFs and standalone batch run scripts.
- Open named studies with folder autocomplete, recent studies and subfolder filters.
- Refresh large studies efficiently and schedule repeatable batch runs.
