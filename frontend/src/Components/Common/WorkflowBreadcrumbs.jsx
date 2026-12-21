import React from "react";
import { Breadcrumbs, Link, Typography, Box } from "@mui/material";
import NavigateNextIcon from "@mui/icons-material/NavigateNext";
import { useSelector } from "react-redux";

const WorkflowBreadcrumbs = () => {
  const { breadcrumbs } = useSelector((state) => state.workflow);

  if (!breadcrumbs || breadcrumbs.length === 0) return null;

  return (
    <Box sx={{ px: 3, py: 1, backgroundColor: "#fafafa" }}>
      <Breadcrumbs separator={<NavigateNextIcon fontSize="small" />}>
        {breadcrumbs.map((crumb, index) => {
          const isLast = index === breadcrumbs.length - 1;
          const crumbKey = [crumb.label, crumb.path, crumb.href].filter(Boolean).join("|");
          return isLast ? (
            <Typography
              key={crumbKey}
              color="text.primary"
              sx={{ fontSize: "0.85rem", fontWeight: 600 }}
            >
              {crumb.label}
            </Typography>
          ) : (
            <Link
              key={crumbKey}
              underline="hover"
              color="inherit"
              sx={{ fontSize: "0.85rem", cursor: "pointer" }}
            >
              {crumb.label}
            </Link>
          );
        })}
      </Breadcrumbs>
    </Box>
  );
};

export default WorkflowBreadcrumbs;
