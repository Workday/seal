import { Box, Tooltip } from "@mui/material";
import { LOAD_TEST_DEFINITIONS } from "../../utils/loadTestDefinitions";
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

/**
 * Dotted-underline label with a real definition on hover.
 * Pass `wrap` to put the tooltip on a whole field (form inputs).
 */
export default function LoadTestTermTooltip({
  term,
  children,
  wrap = false,
  placement = "top",
}) {
  const definition = LOAD_TEST_DEFINITIONS[term];
  const content = children;
  if (!definition) {
    return content;
  }

  if (wrap) {
    return (
      <Tooltip
        title={definition}
        arrow
        placement={placement}
        enterDelay={300}
        describeChild
        slotProps={tooltipSlotProps}
      >
        <Box sx={{ width: "100%", flex: 1, minWidth: 0 }}>{content}</Box>
      </Tooltip>
    );
  }

  return (
    <Tooltip
      title={definition}
      arrow
      placement={placement}
      enterDelay={300}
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

LoadTestTermTooltip.propTypes = {
  term: PropTypes.string,
  children: PropTypes.node,
  wrap: PropTypes.bool,
  placement: PropTypes.string,
};
