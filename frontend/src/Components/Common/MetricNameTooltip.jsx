import { Tooltip } from "@mui/material";
import { definitionForLabel } from "../../utils/metricDefinitions";
import PropTypes from "prop-types";

const tooltipSlotProps = {
  tooltip: {
    sx: {
      fontSize: "0.875rem",
      maxWidth: 360,
      lineHeight: 1.4,
    },
  },
};

export default function MetricNameTooltip({ label, children }) {
  const definition = definitionForLabel(label);
  const content = children ?? label;
  if (!definition) {
    return content;
  }
  return (
    <Tooltip
      title={definition}
      arrow
      placement="top"
      slotProps={tooltipSlotProps}
    >
      <span
        tabIndex={0}
        className="cursor-help border-b border-dotted border-slate-400"
      >
        {content}
      </span>
    </Tooltip>
  );
}

MetricNameTooltip.propTypes = {
  label: PropTypes.string,
  children: PropTypes.node,
};
