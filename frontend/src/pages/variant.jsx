import React, { useEffect, useState } from "react";
import _ from "lodash";
import {
  CircularProgress,
  Container,
  Dialog,
  DialogContent,
  DialogTitle,
  Paper
} from "@mui/material";

import { useParams } from "react-router-dom";
import "./styles.css"; // Import CSS file

import VariantContent from "../components/VariantContent";

import Api from "../Api";

const METADATA_KEYS = {
  M: "mt",
  SNV: "snv",
  SV: "snv",
  INDEL: "snv",
};
const GNOMAD_REQUESTS = {
  M: {
    query: `
      query getMitochondrialVariant($variantId: String!) {
        mitochondrial_variant(variant_id: $variantId, dataset: gnomad_r3) {
          ac_hom
          ac_het
          an
          max_heteroplasmy
        }
      }
    `,
    variantId: (variant, metadata) => `M-${metadata.pos}-${metadata.ref}-${metadata.alt}`,
    frequencies: data => {
      const frequencies = data.data?.mitochondrial_variant;
      return {
        ac_hom: frequencies?.ac_hom,
        ac_het: frequencies?.ac_het,
        an: frequencies?.an,
        af_hom: frequencies?.an > 0 && frequencies.ac_hom != null
          ? frequencies.ac_hom / frequencies.an : null,
        af_het: frequencies?.an > 0 && frequencies.ac_het != null
          ? frequencies.ac_het / frequencies.an : null,
        max_hl: frequencies?.max_heteroplasmy,
      };
    },
  },
};

export function getGnomadFrequencies(data, request) {
  const variantField = request ? "mitochondrial_variant" : "variant";
  if (data.data?.[variantField] === null) {
    return { warning: "Variant is not in gnomAD" };
  }
  if (data.errors?.length) {
    throw new Error(data.errors.map(error => error.message).join("; "));
  }
  if (request) return request.frequencies(data);

  const variant = _.get(data, "data.variant", {});
  const ac_tot = _.get(variant, "joint.ac");
  const an_tot = _.get(variant, "joint.an");
  const af_tot = _.divide(ac_tot, an_tot);
  const hom_tot = _.get(variant, "joint.homozygote_count");
  const hemi_tot = _.get(variant, "joint.hemizygote_count");
  return { ac_tot, an_tot, af_tot, hom_tot, hemi_tot };
}

export default function Variant({pageTitle}) {
  let params = useParams();
  const varId = params.varId;

  const [loading, setLoading] = useState(true);
  const [gnomadLoading, setGnomadLoading] = useState(true);
  const [variant, setVariant] = useState({});
  const [variantMetadata, setVariantMetadata] = useState({});
  const [gnomadFrequencies, setGnomadFrequencies] = useState({});
  const [bvlFrequencies, setbvlFrequencies] = useState({});
  const [variantAnnotations, setVariantAnnotations] = useState([]);
  const [error, setError] = useState(null);

  // Get Variant metadata
  useEffect(() => {
    let active = true;
    setError(null);
    setVariant(null);
    setVariantMetadata(null);
    setGnomadFrequencies(null);
    setbvlFrequencies(null);
    setVariantAnnotations(null);
    setLoading(true);

    Api.get("variant/" + varId)
      .then(({ variant, snv, mt, bvlFrequencies, annotations }) => {
        if (!active) return;
//        console.log("variant", variant);
        setVariant(variant);
        const metadata = { mt, snv };
        setVariantMetadata(metadata[METADATA_KEYS[variant.var_type] ?? "snv"]);
        setbvlFrequencies(bvlFrequencies);
        setVariantAnnotations(annotations);
        setLoading(false);
      })
      .catch((r) => {
        if (!active) return;
        if (r.status == 429) {
          setError(
            "Variant requests are limited on a 24-hour basis. Please try again later"
          );
        } else if (r.status == 404){
          setError("Variant not found");
        } else if (r.status == 403) {
          setError("You are not logged in. Please refresh the page, and log in again.");
        } else {
          setError("Sorry, something went wrong");
        }
        setLoading(false);
      });
    return () => { active = false; };
  }, [varId]);

  useEffect(() => {

    setGnomadLoading(true);
    let active = true;
    if (variant && variant.variant_id) {
      var QUERY = `
    query getVariant($variantId: String!) {
      variant(variantId: $variantId, dataset: gnomad_r4) {
        joint {
          ac
          an
          homozygote_count
        }
      }
    }
    `;
      if (_.includes(["X","Y"], _.get(variantMetadata, 'chr'))) {
      QUERY = `
    query getVariant($variantId: String!) {
      variant(variantId: $variantId, dataset: gnomad_r4) {
        joint {
          ac
          an
          homozygote_count
          hemizygote_count
        }
      }
    }
    `;
      }
      const request = GNOMAD_REQUESTS[variant.var_type];
      const query = request?.query ?? QUERY;
      const variantId = request?.variantId(variant, variantMetadata) ?? variant.variant_id;
      Api.gnomadGraphQLRequest(query, { variantId })
        .then((data) => {
          if (!active) return;
          setGnomadFrequencies(getGnomadFrequencies(data, request));
          setGnomadLoading(false);
        }).catch(e =>{
            if (!active) return;
            console.error(e.message);
            setGnomadLoading(false);
            setGnomadFrequencies({ error: "gnomAD connection error" })
        });
    }
    return () => { active = false; };
  }, [variant, variantMetadata]);

  return (
    <Container maxWidth="xl">
      {error && (
        <Paper
          elevation={3}
          sx={{
            p: 2,
            textAlign: "center",
            marginTop: 2,
            marginBottom: 2,
            color: "red"
          }}
        >
          <strong>{error}</strong>
        </Paper>
      )}

      {loading ? (
        <Dialog
          disableEscapeKeyDown={true}
          open={loading}
          sx={{ textAlign: "center" }}
        >
          <DialogTitle id="LoadingBarTitle">Loading...</DialogTitle>
          <DialogContent>
            <CircularProgress />
          </DialogContent>
        </Dialog>
      ) : (
        <VariantContent
          variant={variant}
          variantMetadata={variantMetadata}
          bvlFrequencies={bvlFrequencies}
          gnomadFrequencies={gnomadFrequencies}
          variantAnnotations={variantAnnotations}
          pageTitle={pageTitle}
          varId={varId}
          gnomadLoading={gnomadLoading}
        />
      )}
    </Container>
  );
}
