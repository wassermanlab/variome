import React from "react";
import {
  Alert, CircularProgress, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, useTheme
} from "@mui/material";
import { alpha } from "@mui/system";

export default function FrequencyTable({
  ariaLabel, metricLabel, localLabel, gnomadLabel, localColumns, gnomadColumns,
  rows, gnomadLoading, gnomadError, gnomadWarning, equalColumnWidths, rowSx
}) {
  const { palette } = useTheme();
  const columnCount = 1 + localColumns.length + gnomadColumns.length;

  return (
    <TableContainer>
      <Table aria-label={ariaLabel}>
        {equalColumnWidths && (
          <colgroup>
            {Array.from({ length: columnCount }, (_, i) => (
              <col key={i} style={{ width: `${100 / columnCount}%` }} />
            ))}
          </colgroup>
        )}
        <TableHead>
          <TableRow>
            <TableCell scope={metricLabel ? "col" : undefined} rowSpan={metricLabel ? 2 : undefined}
              sx={{ borderBottom: "none" }}>{metricLabel}</TableCell>
            <TableCell align="center" colSpan={localColumns.length} scope="colgroup"
              sx={{ borderBottom: "none", backgroundColor: alpha(palette.highlight.main, 0.25) }}>
              {localLabel}
            </TableCell>
            <TableCell align="center" colSpan={gnomadColumns.length} scope="colgroup"
              sx={{ borderBottom: "none", backgroundColor: alpha("#ffbcbc", 0.25) }}>
              {gnomadLabel}
            </TableCell>
          </TableRow>
          <TableRow>
            {!metricLabel && <TableCell sx={{ borderBottom: "none" }} />}
            {[...localColumns, ...gnomadColumns].map((column, i) => (
              <TableCell key={i} align="center" scope="col"
                sx={{ borderBottom: "none", fontWeight: "bold" }}>{column}</TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row, rowIndex) => (
            <TableRow key={row.name} sx={rowSx}>
              <TableCell component="th" scope="row">{row.name}</TableCell>
              {row.local.map((cell, i) => (
                <TableCell key={i} align="center" colSpan={cell.colSpan}>{cell.value}</TableCell>
              ))}
              {gnomadLoading
                ? rowIndex === 0 && (
                    <TableCell colSpan={gnomadColumns.length} rowSpan={rows.length} align="center">
                      <CircularProgress aria-label="Loading gnomAD frequencies" />
                    </TableCell>
                  )
                : row.gnomad.map((cell, i) => (
                    <TableCell key={i} align="center" colSpan={cell.colSpan}>{cell.value}</TableCell>
                  ))}
            </TableRow>
          ))}
          {(gnomadError || gnomadWarning) && (
            <TableRow>
              <TableCell colSpan={1 + localColumns.length} />
              <TableCell colSpan={gnomadColumns.length}>
                <Alert severity={gnomadError ? "error" : "warning"}>{gnomadError || gnomadWarning}</Alert>
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
