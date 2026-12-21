import React, { useEffect, useState } from "react";
import { useDispatch } from "react-redux";
import {
  Alert,
  Autocomplete,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
  Typography,
} from "@mui/material";
import { fetchShareOptions, shareEvaluation } from "../../Redux/Slice/EvalStudioSlice";
import PropTypes from "prop-types";

// Share one evaluation with users and/or teams created in the Admin panel.
// Users can also be typed as an email even if they're not in the Admin list.
export default function ShareEvaluationDialog({ open, evaluation, onClose, onShared }) {
  const dispatch = useDispatch();
  const [options, setOptions] = useState({ users: [], teams: [] });
  const [users, setUsers] = useState([]);
  const [teams, setTeams] = useState([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setUsers(evaluation?.shared_with_users || []);
    setTeams(evaluation?.shared_with_teams || []);
    setError("");
    setLoading(true);
    let cancelled = false;
    Promise.resolve(dispatch(fetchShareOptions()))
      .then((action) => {
        if (cancelled) return;
        if (fetchShareOptions.fulfilled.match(action)) setOptions(action.payload);
        else setError(String(action?.payload || "Could not load users and teams"));
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [open, evaluation, dispatch]);

  const userEmails = (options.users || []).map((u) => u.email || u.user_id).filter(Boolean);

  const handleSave = async () => {
    setSaving(true);
    setError("");
    const action = await dispatch(
      shareEvaluation({
        evaluationId: evaluation?._id,
        users: users.map((u) => String(u).trim().toLowerCase()).filter(Boolean),
        teams,
      })
    );
    setSaving(false);
    if (shareEvaluation.fulfilled.match(action)) {
      onShared?.(action.payload);
      onClose?.();
    } else {
      setError(String(action.payload || action.error?.message || "Share failed"));
    }
  };

  return (
    <Dialog open={!!open} onClose={onClose} maxWidth="sm" fullWidth data-testid="share-evaluation-dialog">
      <DialogTitle>Share "{evaluation?.evaluation_name}"</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2, pt: "8px !important" }}>
        <Typography variant="body2" color="text.secondary">
          People you share with can view and run this evaluation. Only you can share or delete it.
          Users and teams are managed in the Admin panel.
        </Typography>
        {loading && <CircularProgress size={20} data-testid="share-loading" />}
        <Autocomplete
          multiple
          freeSolo
          options={userEmails}
          value={users}
          onChange={(_, v) => setUsers(v)}
          renderTags={(value, getTagProps) =>
            value.map((opt, index) => (
              <Chip size="small" label={opt} {...getTagProps({ index })} key={opt} data-testid={`share-user-${opt}`} />
            ))
          }
          renderInput={(params) => (
            <TextField {...params} label="Users (email)" size="small" placeholder="Add user"
              inputProps={{ ...params.inputProps, "data-testid": "share-users-input" }} />
          )}
        />
        <Autocomplete
          multiple
          options={options.teams || []}
          value={teams}
          onChange={(_, v) => setTeams(v)}
          renderTags={(value, getTagProps) =>
            value.map((opt, index) => (
              <Chip size="small" label={opt} {...getTagProps({ index })} key={opt} data-testid={`share-team-${opt}`} />
            ))
          }
          renderInput={(params) => (
            <TextField {...params} label="Teams" size="small" placeholder="Add team"
              inputProps={{ ...params.inputProps, "data-testid": "share-teams-input" }} />
          )}
        />
        {error && <Alert severity="error" data-testid="share-error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={handleSave} disabled={saving || !evaluation?._id}
          data-testid="share-save">
          {saving ? "Saving..." : "Save"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

ShareEvaluationDialog.propTypes = {
  open: PropTypes.bool,
  evaluation: PropTypes.object,
  onClose: PropTypes.func,
  onShared: PropTypes.func,
};
