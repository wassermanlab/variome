import React from 'react';
import {
  Card,
  CardContent,
  Grid,
  Typography,
} from '@mui/material';
import _ from 'lodash';
import FrequencyTable from './FrequencyTable';

const DECIMALS = 4;

function createData(name, total, xx, xy, gnomad) {
  if (_.isNumber(gnomad)) {
    if (!_.isInteger(gnomad)) {
      gnomad = gnomad.toFixed(DECIMALS);
    }
  } else if (!_.isString(gnomad)) {
    gnomad = '...'
  }

  if (!_.isEmpty(total)) {
    total = _.round(total, DECIMALS);
  }
  if (!_.isEmpty(xx)) {
    xx = _.round(xx, DECIMALS);
  }
  if (!_.isEmpty(xy)) {
    xy = _.round(xy, DECIMALS);
  }

  function numberOrDash(value) {
    if (_.isUndefined(value) || _.isNull(value)) {
      return '-';
    } else {
      return value;
    }
  }

  total = numberOrDash(total);
  xx = numberOrDash(xx);
  xy = numberOrDash(xy);

  return { name, total, xx, xy, gnomad };
}


export default function PopFrequencies({ bvlFrequencies, gnomadFrequencies, pageTitle, gnomadLoading, variantMetadata }) {
  var rows = []

  rows = [
    createData(
      'Allele Count',
      _.get(bvlFrequencies, "ac_tot", "-"),
      _.get(bvlFrequencies, "ac_xx", "-"),
      _.get(bvlFrequencies, "ac_xy", "-"),
      _.get(gnomadFrequencies, "ac_tot", "-"),
    ),
    createData(
      'Allele Number',
      _.get(bvlFrequencies, "an_tot", "-"),
      _.get(bvlFrequencies, "an_xx", "-"),
      _.get(bvlFrequencies, "an_xy", "-"),
      _.get(gnomadFrequencies, "an_tot", "-"),
    ),
    createData(
      'Allele Frequency',
      _.get(bvlFrequencies, "af_tot", "-"),
      _.get(bvlFrequencies, "af_xx", "-"),
      _.get(bvlFrequencies, "af_xy", "-"),
      _.get(gnomadFrequencies, "af_tot", "-"),
    ),
    createData(
      'No. of Homozygotes',
      _.get(bvlFrequencies, "hom_tot", "-"),
      _.get(bvlFrequencies, "hom_xx", "-"),
      _.get(bvlFrequencies, "hom_xy", "-"),
      _.get(gnomadFrequencies, "hom_tot", "-"),
    )
  ];
  if (_.includes(['X','Y'], _.get(variantMetadata, 'chr'))) {
    rows = [...rows, 
    createData(
      'No. of Hemizygotes',
      _.get(bvlFrequencies, "hemi_tot", "-"),
      _.get(bvlFrequencies, "hemi_xx", "-"),
      _.get(bvlFrequencies, "hemi_xy", "-"),
      _.get(gnomadFrequencies, "hemi_tot", "-"),
    )];
  }

  return (
    <React.Fragment>
      <Card>
        <CardContent>
          <Grid container>
            <Grid item xs={12}>
              <Typography variant="h4" sx={{ fontWeight: 'light', paddingBottom: '2%' }}>
                {pageTitle} Frequencies
              </Typography>
            </Grid>
            <Grid item xs={12}>
              <FrequencyTable ariaLabel="simple table" localLabel={pageTitle} gnomadLabel="gnomAD v4"
                localColumns={['Total', 'XX', 'XY']} gnomadColumns={['Total']} equalColumnWidths
                rows={rows.map(row => ({
                  name: row.name,
                  local: [row.total, row.xx, row.xy].map(value => ({ value })),
                  gnomad: [{ value: row.gnomad }],
                }))}
                gnomadLoading={gnomadLoading} gnomadError={gnomadFrequencies?.error}
                gnomadWarning={gnomadFrequencies?.warning}
                rowSx={{ '&:last-child td, &:last-child th': { border: 0 } }} />
            </Grid>
          </Grid>
        </CardContent>
      </Card>
    </React.Fragment>
  )
}
