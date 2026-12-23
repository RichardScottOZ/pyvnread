# Public Sample Corpus Provenance

Every test and validation figure in `pyvnread` is derived strictly from publicly released statutory government mineral-exploration archives. No private, commercial, or proprietary software files are committed to this repository; `fetch_vulcan_samples.py` reproduces the local `vulcan_samples/` corpus directly from official government portals.

| Tag | Jurisdiction & Portal | Report / Package | Vulcan Files Verified | Paired Open-Format Witnesses |
| :--- | :--- | :--- | :--- | :--- |
| `wa_munda19` | Western Australia — DMIRS WAMEX | Munda Nickel Resource Model (2019) | `munda_260919.bmf` (`TBMS2.0`, 430,364 blocks, 22 vars) | `munda_260919.csv` (430,364 exact rows), `Block model details.pdf`, `ore_shoot.dxf`, `munda_tofr.dxf`, `basal_surface.dxf` |
| `wa_corona12` | Western Australia — DMIRS WAMEX | Corona / FP / Two Boys Resource Models (2011–2012) | 3 × `TBMS2.0` `.bmf` (`Corona_res_april2012.bmf`, `FP_Jan12_res.bmf`, `twoboys_resource_jun11.bmf` — 1,826,099 blocks) | Schema volume conservation (100.0000% on FP & Two Boys; topo-clipped Corona) |
| `wa_rocklea12` | Western Australia — DMIRS WAMEX | Rocklea Iron Ore Resource Estimate (2012) | 6 × `vulZ` v2 LZF `.00t` (`CL_01`, `fe48_03`, `lease`, `RN_CLAY_02/03`, `RN_Shell`), 2 × Classic `.bmf` (`RN_0512_ok.bmf`, `drg_0512_ok.bmf`), `30122012.dhd2.isis` | 7 × exact CSV table exports (`collar`, `survey`, `assay`, `rec`, `magsus`, `wtab`, `lith` = 35,306 rows) + `RN_Shell.00t` ↔ `RN_0512_ok.bmf` geometry |
| `wa_a087055` | Western Australia — DMIRS WAMEX | Report A087055 (Duck Creek, 2010) | 3 × raw `.00t`, `dck_dh.dhs.isis`, `rtpdmh.dgd.isis` (`vulZ` v1 zlib Design DB, 93,695 recs) | Companion Duck Creek CSVs & MapInfo TABs |
| `wa_a087632` | Western Australia — DMIRS WAMEX | Report A087632 (Prairie Downs / Newman, 2010) | `newmpd.dg1`, `ore_mm_GridA_1.00t`, `newmpd_100401.geo.isis` (`01.05`), `newm100414.cmp.isis`, `newm_pd_mastsect_100418.dgd.isis` (`vulZ` v1 zlib, 1.88M recs) | Multi-table structural & EOF verification |
| `qld_cr100102` | Queensland — GSQ Open Data Portal | Report CR100102 (2016) | `arcfeb17.clg.isis` (`ISIS_DSN:01.06`, 11,914 recs across `COORDS`, `LITHO`, `ASSAY`) | 0 B EOF remainder & schema verification |
| `vic_el4020` | Victoria — Geological Survey of Victoria (GSV) | Tenements EL3747–EL4602 (`EL4020_33694` Dunolly) | 3 × raw `.00t` (`MUR_A/B/C.00t`, closed solids) + 11 × `.arch_d` (`FMT_2`, 5,390 vertices including `geol.qrc.arch_d` and `gps_fence.arch_d`) | Euler closed-mesh check (`T = 2V - 4`) |
| `vic_el4363_sta` | Victoria — Geological Survey of Victoria (GSV) | Tenements Jul2010–Mar2012 (`EL4363_37649` St Arnaud) | 14 × raw `.00t` with 37-key little-endian property dictionary footers | 0 B remainder after 24 B record alignment |
| `tas_el16_2021` | Tasmania — Mineral Resources Tasmania (MRT) | EL16/2010 2021 Geological Model | `TAS.DG1` | Verified section/extent metadata |
