import React from "react";
import { useParams, useNavigate, useLocation } from "react-router-dom";
import { Box, Typography } from "@mui/material";
import LoadTestList from "./LoadTestList";
import LoadTestForm from "./LoadTestForm";
import LoadTestDetail from "./LoadTestDetail";

const LoadTest = () => {
  const { loadTestId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();

  const isNewForm = location.pathname === "/load-test/new";

  return (
    <Box sx={{ mt: 3 }}>
      <Typography variant="h5" sx={{ mb: 2, fontWeight: 600 }} className="no-print">
        Load Test
      </Typography>
      {isNewForm ? (
        <LoadTestForm onClose={() => navigate("/load-test")} />
      ) : loadTestId ? (
        <LoadTestDetail loadTestId={loadTestId} onClose={() => navigate("/load-test")} />
      ) : (
        <LoadTestList
          onNewTest={() => navigate("/load-test/new")}
          onViewDetail={(id) => navigate(`/load-test/${id}`)}
        />
      )}
    </Box>
  );
};

export default LoadTest;
