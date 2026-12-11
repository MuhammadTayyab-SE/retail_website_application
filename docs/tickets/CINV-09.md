# CINV-09 — Four-tab product editor

Add and Edit Product share Basic Info, Variants, Photos and Availability. A single multipart submission validates and saves the product, the default and optional variants, each gallery, and opening stock or thresholds together. The parent selector narrows category choices and the server checks the selected pair. The Featured flag is saved independently of storefront ranking.

The initial HTML transfers inert templates for all four sections. The browser mounts a section's controls only when selected and leaves mounted fields intact across switches. Submit mounts untouched fields so their defaults are included. The Photos section initializes only the selected gallery's controls. Selection, keyboard tab navigation and error routing use the existing admin page and shared photo routines.

Django system and migration checks, scoped Ruff, JavaScript syntax and diff checks passed. A PostgreSQL read-only probe rendered the four-tab multipart Add Product view and validated a default plus an additional variant with separate photo uploads. Integration tests cover an atomic two-variant save, parent validation and late rollback of the product, stock, photos and uploaded files. Write execution and browser viewport checks remain pending.
