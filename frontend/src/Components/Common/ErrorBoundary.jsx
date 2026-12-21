// Lightweight React error boundary so a single broken sub-tree doesn't
// blank the whole page. Useful around heavy dashboards (Simulation,
// Judge, Monitoring) that fan out into many independent sub-tabs.
import React from "react";
import { Alert, AlertTitle, Box, Button, Collapse } from "@mui/material";

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null, info: null, expanded: false };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary] caught:", error, info);
    this.setState({ info });
  }
  reset = () => this.setState({ error: null, info: null, expanded: false });
  render() {
    const { error, info, expanded } = this.state;
    if (!error) return this.props.children;
    return (
      <Box sx={{ p: 2 }}>
        <Alert severity="error" action={<Button size="small" onClick={this.reset}>Retry</Button>}>
          <AlertTitle>{this.props.label || "Something went wrong"}</AlertTitle>
          <Box sx={{ fontFamily: "monospace", fontSize: 12 }}>
            {error?.toString?.() || String(error)}
          </Box>
          <Button
            size="small"
            sx={{ mt: 1 }}
            onClick={() => this.setState({ expanded: !expanded })}
          >
            {expanded ? "Hide" : "Show"} stack
          </Button>
          <Collapse in={expanded}>
            <Box
              sx={{
                fontFamily: "monospace",
                fontSize: 11,
                whiteSpace: "pre-wrap",
                background: "#fafafa",
                p: 1,
                mt: 1,
                maxHeight: 240,
                overflow: "auto",
              }}
            >
              {info?.componentStack || "(no stack)"}
            </Box>
          </Collapse>
        </Alert>
      </Box>
    );
  }
}
