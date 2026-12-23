import React from "react";
import { Box, Grid } from "@mui/material";

import VariantDetails from "./VariantDetails";
import References from "./References";
import PopFrequencies from "./PopFrequencies";
import MitochondrialFrequencies from "./MitochondrialFrequencies";
import Annotations from "./Annotations";

export function VariantContent({
  variant, variantMetadata, bvlFrequencies, gnomadFrequencies,
  variantAnnotations, pageTitle, varId, gnomadLoading
}) {
  const isMitochondrial = variant?.var_type === "M";
  const Frequencies = isMitochondrial ? MitochondrialFrequencies : PopFrequencies;

  return (
    <Box sx={{ display: "flex", flexDirection: "column" }}>
      <Grid container spacing={2} className="flex-container">
        <Grid item xs={12} md={6} className="flex-item ">
          <VariantDetails
            variant={variant}
            variantMetadata={variantMetadata}
            bvlFrequencies={bvlFrequencies}
          />
        </Grid>
        <Grid item xs={12} md={6} className="flex-item">
          <References variant={variant} variantMetadata={variantMetadata} />
        </Grid>
        <Grid item xs={12} className={isMitochondrial ? undefined : "gridItem"}>
          <Frequencies
            bvlFrequencies={bvlFrequencies}
            gnomadFrequencies={gnomadFrequencies}
            pageTitle={pageTitle}
            gnomadLoading={gnomadLoading}
            variantMetadata={variantMetadata}
          />
        </Grid>
        <Annotations varId={varId} variantAnnotations={variantAnnotations} />
      </Grid>
    </Box>
  );
}

export default VariantContent;
