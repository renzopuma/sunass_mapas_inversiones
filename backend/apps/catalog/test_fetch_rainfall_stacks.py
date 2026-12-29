"""Partes puras de ``fetch_chirps_rainfall`` y ``fetch_cpc_rainfall`` (sin red)."""

from datetime import date, timedelta

import numpy as np
import pytest
from rasterio.transform import Affine

from apps.catalog.management.commands import fetch_chirps_rainfall as chirps
from apps.catalog.management.commands import fetch_cpc_rainfall as cpc

OBS = date(2026, 11, 10)


def test_plan_de_fechas_cubre_anios_base_y_el_observado_solo_hasta_la_fecha():
    plan = chirps.date_plan(OBS, 1998, 2025, 36, 7)
    assert len(plan) == 28 * 44 + 30  # 44 días por año base + 30 días del año observado
    assert max(plan) == OBS and min(d for d in plan if d.year == 2026) == OBS - timedelta(days=29)
    assert date(2025, 11, 17) in plan and date(2026, 11, 11) not in plan  # +7 solo en años base


def test_29_febrero_usa_el_28_en_otros_anios():
    assert chirps.anchor_for(2023, date(2024, 2, 29)) == date(2023, 2, 28)
    assert chirps.anchor_for(2023, OBS) == date(2023, 11, 10)


def test_urls_chirps_final_y_prelim():
    final, prelim = chirps.urls_for(date(2026, 3, 5))
    assert final == ("final", f"{chirps.BASE}/final/sat/2026/chirps-v3.0.sat.2026.03.05.tif")
    assert prelim[1].endswith("/prelim/sat/2026/chirps-v3.0.prelim.2026.03.05.tif")


def test_ventana_chirps_alineada_a_la_grilla_global():
    win = chirps._window(Affine(0.05, 0, -180.0, 0, -0.05, 60.0), chirps.DEFAULT_BBOX)
    assert (win.col_off, win.row_off) == (1960, 1158)
    assert (win.width, win.height) == (290, 424)


def test_grilla_cpc_del_peru():
    r0, r1, c0, c1 = cpc.grid_indices(cpc.DEFAULT_BBOX)
    assert (r0, r1, c0, c1) == (175, 218, 556, 584)
    # centro de la primera celda: lat 89,75 - 0,5 r, lon 0,25 + 0,5 c (0..360)
    assert 89.75 - 0.5 * r0 == pytest.approx(2.25) and 0.25 + 0.5 * c0 - 360 == pytest.approx(-81.75)


def test_parse_ascii_dap2_convierte_faltante_en_nan_no_en_cero():
    text = ("Dataset {...}\n---------\nprecip.precip[2][2][3]\n"
            "[0][0], 1.5, -9.96921E36, 0.0\n[0][1], 2.0, 3.0, 4.0\n"
            "[1][0], -9.96921E36, -9.96921E36, 7.25\n[1][1], 0.0, 0.0, 0.0\n\nprecip.time[2]\n1104504.0, 1104528.0\n")
    arr = cpc.parse_ascii(text, 2, 2, 3)
    assert arr.shape == (2, 2, 3)
    assert np.isnan(arr[0, 0, 1]) and arr[0, 0, 2] == 0.0  # cero medido != faltante
    assert arr[1, 0, 2] == 7.25 and np.isnan(arr[1, 0, 0])
