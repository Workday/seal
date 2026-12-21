import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import Swal from "sweetalert2";
import {
  Autocomplete,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import AddIcon from "@mui/icons-material/Add";
import PersonOffIcon from "@mui/icons-material/PersonOff";
import PersonRemoveIcon from "@mui/icons-material/PersonRemove";
import {
  fetchUsers,
  createUser,
  assignRole,
  deactivateUser,
  fetchTeams,
  createTeam,
  addTeamMember,
  removeTeamMember,
  fetchQuotas,
  setQuota,
  fetchAuditLog,
} from "../../Redux/Slice/AdminSlice";
import PropTypes from "prop-types";

const ROLES = ["admin", "manager", "evaluator", "viewer"];

const ROLE_COLORS = { admin: "error", manager: "warning", evaluator: "primary", viewer: "default" };

// The admin API returns {error: "..."} with HTTP 200 for validation problems,
// so check the payload as well as the thunk status. Returns true on success.
export function reportAdminResult(action, successTitle) {
  const err =
    action?.error?.message ||
    action?.payload?.error ||
    (action?.payload?.detail && JSON.stringify(action.payload.detail));
  if (err) {
    Swal.fire({ icon: "error", title: "Action failed", text: String(err) });
    return false;
  }
  if (successTitle) {
    Swal.fire({ toast: true, position: "top-end", icon: "success", title: successTitle,
      showConfirmButton: false, timer: 2500 });
  }
  return true;
}

function TabPanel({ children, value, index }) {
  return value === index ? <Box sx={{ pt: 2 }}>{children}</Box> : null;
}

// ---------- Users Tab ----------
function UsersTab() {
  const dispatch = useDispatch();
  const { users, status } = useSelector((state) => state.admin);
  const [openAdd, setOpenAdd] = useState(false);
  const [newUser, setNewUser] = useState({ email: "", display_name: "", role: "viewer" });

  useEffect(() => {
    dispatch(fetchUsers());
  }, [dispatch]);

  const handleCreate = () => {
    dispatch(createUser(newUser)).then((action) => {
      if (!reportAdminResult(action, `User ${action.payload?.status || "saved"}`)) return;
      setOpenAdd(false);
      setNewUser({ email: "", display_name: "", role: "viewer" });
      dispatch(fetchUsers());
    });
  };

  const handleRoleChange = (userId, role) => {
    dispatch(assignRole({ userId, role })).then((action) => {
      reportAdminResult(action);
      dispatch(fetchUsers());
    });
  };

  const handleDeactivate = (userId) => {
    dispatch(deactivateUser({ userId })).then((action) => {
      reportAdminResult(action, "User deactivated");
      dispatch(fetchUsers());
    });
  };

  return (
    <Box>
      <Box sx={{ display: "flex", justifyContent: "space-between", mb: 2 }}>
        <Typography variant="h6">Users</Typography>
        <Box>
          <IconButton onClick={() => dispatch(fetchUsers())} size="small" sx={{ mr: 1 }}>
            <RefreshIcon />
          </IconButton>
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setOpenAdd(true)} size="small">
            Add User
          </Button>
        </Box>
      </Box>

      {status === "loading" ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
          <CircularProgress />
        </Box>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>User ID</TableCell>
                <TableCell>Email</TableCell>
                <TableCell>Display Name</TableCell>
                <TableCell>Role</TableCell>
                <TableCell>Team</TableCell>
                <TableCell>Active</TableCell>
                <TableCell>Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {(users || []).map((u) => (
                <TableRow key={u.user_id}>
                  <TableCell sx={{ fontFamily: "monospace", fontSize: 12 }}>{u.user_id}</TableCell>
                  <TableCell>{u.email}</TableCell>
                  <TableCell>{u.display_name}</TableCell>
                  <TableCell>
                    <FormControl size="small" sx={{ minWidth: 120 }}>
                      <Select
                        value={u.role || "viewer"}
                        onChange={(e) => handleRoleChange(u.user_id, e.target.value)}
                        size="small"
                      >
                        {ROLES.map((r) => (
                          <MenuItem key={r} value={r}>{r}</MenuItem>
                        ))}
                      </Select>
                    </FormControl>
                  </TableCell>
                  <TableCell>{u.team_id || "—"}</TableCell>
                  <TableCell>
                    <Chip
                      label={u.is_active ? "Active" : "Inactive"}
                      color={u.is_active ? "success" : "default"}
                      size="small"
                    />
                  </TableCell>
                  <TableCell>
                    <Tooltip title="Deactivate user">
                      <span>
                        <IconButton
                          size="small"
                          color="error"
                          disabled={!u.is_active}
                          onClick={() => handleDeactivate(u.user_id)}
                        >
                          <PersonOffIcon fontSize="small" />
                        </IconButton>
                      </span>
                    </Tooltip>
                  </TableCell>
                </TableRow>
              ))}
              {(!users || users.length === 0) && (
                <TableRow>
                  <TableCell colSpan={7} align="center">No users found</TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Dialog open={openAdd} onClose={() => setOpenAdd(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Add User</DialogTitle>
        <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2, pt: "8px !important" }}>
          <TextField label="Email" value={newUser.email} size="small" fullWidth
            onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
          <TextField label="Display Name" value={newUser.display_name} size="small" fullWidth
            onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })} />
          <FormControl size="small" fullWidth>
            <InputLabel>Role</InputLabel>
            <Select value={newUser.role} label="Role"
              onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}>
              {ROLES.map((r) => <MenuItem key={r} value={r}>{r}</MenuItem>)}
            </Select>
          </FormControl>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpenAdd(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleCreate} disabled={!newUser.email}>Create</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

// ---------- Teams Tab ----------
function TeamsTab() {
  const dispatch = useDispatch();
  const { teams, users } = useSelector((state) => state.admin);
  const [openCreate, setOpenCreate] = useState(false);
  const [openMember, setOpenMember] = useState(false);
  const [selectedTeam, setSelectedTeam] = useState(null);
  const [newTeam, setNewTeam] = useState({ team_name: "", org_id: "" });
  const [memberUserId, setMemberUserId] = useState("");

  useEffect(() => {
    dispatch(fetchTeams());
    dispatch(fetchUsers());
  }, [dispatch]);

  const userEmails = (users || [])
    .filter((u) => u.is_active !== false)
    .map((u) => u.email || u.user_id)
    .filter(Boolean);

  const handleCreateTeam = () => {
    dispatch(createTeam(newTeam)).then((action) => {
      if (!reportAdminResult(action, "Team created")) return;
      setOpenCreate(false);
      setNewTeam({ team_name: "", org_id: "" });
      dispatch(fetchTeams());
    });
  };

  const handleAddMember = () => {
    if (!selectedTeam || !memberUserId) return;
    dispatch(addTeamMember({ teamName: selectedTeam, userId: memberUserId.trim().toLowerCase() })).then((action) => {
      if (!reportAdminResult(action)) return;
      setMemberUserId("");
      dispatch(fetchTeams());
    });
  };

  const handleRemoveMember = (teamName, userId) => {
    dispatch(removeTeamMember({ teamName, userId })).then((action) => {
      reportAdminResult(action);
      dispatch(fetchTeams());
    });
  };

  return (
    <Box>
      <Box sx={{ display: "flex", justifyContent: "space-between", mb: 2 }}>
        <Typography variant="h6">Teams</Typography>
        <Box>
          <IconButton onClick={() => dispatch(fetchTeams())} size="small" sx={{ mr: 1 }}>
            <RefreshIcon />
          </IconButton>
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setOpenCreate(true)} size="small">
            Create Team
          </Button>
        </Box>
      </Box>

      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Team Name</TableCell>
              <TableCell>Org ID</TableCell>
              <TableCell>Members</TableCell>
              <TableCell>Shared Collections</TableCell>
              <TableCell>Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {(teams || []).map((t) => (
              <TableRow key={t.team_name}>
                <TableCell>{t.team_name}</TableCell>
                <TableCell sx={{ fontFamily: "monospace", fontSize: 12 }}>{t.org_id}</TableCell>
                <TableCell>
                  {(t.members || []).length === 0
                    ? 0
                    : (t.members || []).map((m) => (
                        <Chip key={m} label={m} size="small" sx={{ mr: 0.5, mb: 0.5 }} />
                      ))}
                </TableCell>
                <TableCell>{t.shared_collections?.length ?? t.shared_collections_count ?? 0}</TableCell>
                <TableCell>
                  <Button
                    size="small"
                    startIcon={<AddIcon />}
                    onClick={() => { setSelectedTeam(t.team_name); setOpenMember(true); }}
                  >
                    Manage Members
                  </Button>
                </TableCell>
              </TableRow>
            ))}
            {(!teams || teams.length === 0) && (
              <TableRow>
                <TableCell colSpan={5} align="center">No teams found</TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>

      <Dialog open={openCreate} onClose={() => setOpenCreate(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Create Team</DialogTitle>
        <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2, pt: "8px !important" }}>
          <TextField label="Team Name" value={newTeam.team_name} size="small" fullWidth
            onChange={(e) => setNewTeam({ ...newTeam, team_name: e.target.value })} />
          <TextField label="Org ID" value={newTeam.org_id} size="small" fullWidth
            onChange={(e) => setNewTeam({ ...newTeam, org_id: e.target.value })} />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpenCreate(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleCreateTeam} disabled={!newTeam.team_name}>Create</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={openMember} onClose={() => setOpenMember(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Manage Members -- {selectedTeam}</DialogTitle>
        <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2, pt: "8px !important" }}>
          <Box sx={{ display: "flex", gap: 1 }}>
            <Autocomplete
              freeSolo
              fullWidth
              options={userEmails}
              inputValue={memberUserId}
              onInputChange={(_, v) => setMemberUserId(v || "")}
              renderInput={(params) => (
                <TextField {...params} label="User (email)" size="small"
                  inputProps={{ ...params.inputProps, "data-testid": "team-member-input" }} />
              )}
            />
            <Button variant="contained" onClick={handleAddMember} disabled={!memberUserId} size="small">Add</Button>
          </Box>
          {selectedTeam && (teams || []).find((t) => t.team_name === selectedTeam)?.members?.map((m) => (
            <Box key={m} sx={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <Typography variant="body2" sx={{ fontFamily: "monospace" }}>{m}</Typography>
              <IconButton size="small" color="error" onClick={() => handleRemoveMember(selectedTeam, m)}>
                <PersonRemoveIcon fontSize="small" />
              </IconButton>
            </Box>
          ))}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpenMember(false)}>Close</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

// ---------- Quotas Tab ----------
function QuotasTab() {
  const dispatch = useDispatch();
  const { quotas } = useSelector((state) => state.admin);
  const [entityId, setEntityId] = useState("");
  const [form, setForm] = useState({
    max_collections: "",
    max_evaluations_per_day: "",
    max_storage_mb: "",
    max_api_calls_per_hour: "",
  });

  const handleLookup = () => {
    if (entityId) dispatch(fetchQuotas(entityId));
  };

  useEffect(() => {
    if (quotas) {
      setForm({
        max_collections: quotas.max_collections ?? "",
        max_evaluations_per_day: quotas.max_evaluations_per_day ?? "",
        max_storage_mb: quotas.max_storage_mb ?? "",
        max_api_calls_per_hour: quotas.max_api_calls_per_hour ?? "",
      });
    }
  }, [quotas]);

  const handleSave = () => {
    const payload = { entity_id: entityId };
    Object.entries(form).forEach(([k, v]) => {
      if (v !== "") payload[k] = Number(v);
    });
    dispatch(setQuota(payload));
  };

  return (
    <Box>
      <Typography variant="h6" sx={{ mb: 2 }}>Quotas</Typography>
      <Box sx={{ display: "flex", gap: 1, mb: 3 }}>
        <TextField
          label="User or Team ID"
          value={entityId}
          onChange={(e) => setEntityId(e.target.value)}
          size="small"
          sx={{ minWidth: 280 }}
        />
        <Button variant="outlined" onClick={handleLookup} disabled={!entityId}>
          Lookup
        </Button>
      </Box>

      <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 2, maxWidth: 480 }}>
        {[
          ["max_collections", "Max Collections"],
          ["max_evaluations_per_day", "Max Evaluations / Day"],
          ["max_storage_mb", "Max Storage (MB)"],
          ["max_api_calls_per_hour", "Max API Calls / Hour"],
        ].map(([key, label]) => (
          <TextField
            key={key}
            label={label}
            type="number"
            value={form[key]}
            onChange={(e) => setForm({ ...form, [key]: e.target.value })}
            size="small"
          />
        ))}
      </Box>

      <Button variant="contained" onClick={handleSave} disabled={!entityId} sx={{ mt: 2 }}>
        Save Quotas
      </Button>
    </Box>
  );
}

// ---------- Audit Log Tab ----------
function AuditLogTab() {
  const dispatch = useDispatch();
  const { auditLog } = useSelector((state) => state.admin);
  const [filters, setFilters] = useState({ userId: "", action: "", hours: 24 });

  useEffect(() => {
    dispatch(fetchAuditLog({ hours: filters.hours }));
  }, [dispatch]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleFilter = () => {
    const params = {};
    if (filters.userId) params.userId = filters.userId;
    if (filters.action) params.action = filters.action;
    if (filters.hours) params.hours = filters.hours;
    dispatch(fetchAuditLog(params));
  };

  return (
    <Box>
      <Typography variant="h6" sx={{ mb: 2 }}>Audit Log</Typography>
      <Box sx={{ display: "flex", gap: 1, mb: 2, flexWrap: "wrap" }}>
        <TextField label="User ID" value={filters.userId} size="small" sx={{ minWidth: 200 }}
          onChange={(e) => setFilters({ ...filters, userId: e.target.value })} />
        <TextField label="Action" value={filters.action} size="small" sx={{ minWidth: 200 }}
          onChange={(e) => setFilters({ ...filters, action: e.target.value })} />
        <TextField label="Time Range (hours)" type="number" value={filters.hours} size="small" sx={{ width: 150 }}
          onChange={(e) => setFilters({ ...filters, hours: e.target.value })} />
        <Button variant="outlined" onClick={handleFilter}>Apply</Button>
      </Box>

      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Timestamp</TableCell>
              <TableCell>User ID</TableCell>
              <TableCell>Action</TableCell>
              <TableCell>Details</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {(auditLog || []).map((entry, idx) => (
              <TableRow key={entry.id || idx}>
                <TableCell sx={{ whiteSpace: "nowrap", fontSize: 12 }}>{new Date(entry.timestamp).toLocaleString()}</TableCell>
                <TableCell sx={{ fontFamily: "monospace", fontSize: 12 }}>{entry.user_id}</TableCell>
                <TableCell><Chip label={entry.action} size="small" color={ROLE_COLORS[entry.action] || "default"} /></TableCell>
                <TableCell sx={{ fontSize: 12, maxWidth: 400, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {typeof entry.details === "object" ? JSON.stringify(entry.details) : entry.details}
                </TableCell>
              </TableRow>
            ))}
            {(!auditLog || auditLog.length === 0) && (
              <TableRow><TableCell colSpan={4} align="center">No audit events found</TableCell></TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>
    </Box>
  );
}

// ---------- Main AdminPanel ----------
export default function AdminPanel() {
  usePageTitle("Admin");
  const [tab, setTab] = useState(0);

  return (
    <Box sx={{ py: 2 }}>
      <Typography variant="h5" sx={{ mb: 1 }}>Admin Panel</Typography>
      <Paper variant="outlined" sx={{ px: 2, pb: 2 }}>
        <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={{ borderBottom: 1, borderColor: "divider" }}>
          <Tab label="Users" />
          <Tab label="Teams" />
          <Tab label="Quotas" />
          <Tab label="Audit Log" />
        </Tabs>
        <TabPanel value={tab} index={0}><UsersTab /></TabPanel>
        <TabPanel value={tab} index={1}><TeamsTab /></TabPanel>
        <TabPanel value={tab} index={2}><QuotasTab /></TabPanel>
        <TabPanel value={tab} index={3}><AuditLogTab /></TabPanel>
      </Paper>
    </Box>
  );
}

TabPanel.propTypes = {
  children: PropTypes.node,
  value: PropTypes.any,
  index: PropTypes.number,
};
