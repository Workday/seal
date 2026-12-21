import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchUsers = createAsyncThunk(
  "admin/fetchUsers",
  async ({ teamId, role } = {}) => {
    const params = new URLSearchParams();
    if (teamId) params.append("team_id", teamId);
    if (role) params.append("role", role);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const response = await axios.get(`${API_URL}/admin/users${qs}`);
    return response.data;
  }
);

export const createUser = createAsyncThunk(
  "admin/createUser",
  async (payload) => {
    const email = (payload?.email || "").trim().toLowerCase();
    const response = await axios.post(`${API_URL}/admin/users`, {
      ...payload,
      email,
      user_id: payload?.user_id || email,
    });
    return response.data;
  }
);

export const assignRole = createAsyncThunk(
  "admin/assignRole",
  async ({ userId, role, assignedBy }) => {
    const response = await axios.put(`${API_URL}/admin/users/${encodeURIComponent(userId)}/role`, {
      role,
      assigned_by: assignedBy,
    });
    return response.data;
  }
);

export const deactivateUser = createAsyncThunk(
  "admin/deactivateUser",
  async ({ userId, deactivatedBy }) => {
    const response = await axios.put(
      `${API_URL}/admin/users/${encodeURIComponent(userId)}/deactivate`,
      { deactivated_by: deactivatedBy }
    );
    return response.data;
  }
);

export const fetchUserPermissions = createAsyncThunk(
  "admin/fetchPermissions",
  async (userId) => {
    const response = await axios.get(
      `${API_URL}/admin/users/${userId}/permissions`
    );
    return response.data;
  }
);

export const fetchTeams = createAsyncThunk(
  "admin/fetchTeams",
  async (orgId) => {
    const params = orgId ? `?org_id=${orgId}` : "";
    const response = await axios.get(`${API_URL}/admin/teams${params}`);
    return response.data;
  }
);

export const createTeam = createAsyncThunk(
  "admin/createTeam",
  async (payload) => {
    const response = await axios.post(`${API_URL}/admin/teams`, payload);
    return response.data;
  }
);

export const addTeamMember = createAsyncThunk(
  "admin/addTeamMember",
  async ({ teamName, userId, addedBy }) => {
    const response = await axios.post(
      `${API_URL}/admin/teams/${encodeURIComponent(teamName)}/members`,
      { user_id: userId, added_by: addedBy }
    );
    return response.data;
  }
);

export const removeTeamMember = createAsyncThunk(
  "admin/removeTeamMember",
  async ({ teamName, userId, removedBy }) => {
    const response = await axios.delete(
      `${API_URL}/admin/teams/${encodeURIComponent(teamName)}/members/${encodeURIComponent(userId)}`,
      { data: { removed_by: removedBy } }
    );
    return response.data;
  }
);

export const fetchQuotas = createAsyncThunk(
  "admin/fetchQuotas",
  async (entityId) => {
    const response = await axios.get(`${API_URL}/admin/quotas/${entityId}`);
    return response.data;
  }
);

export const setQuota = createAsyncThunk(
  "admin/setQuota",
  async (payload) => {
    const response = await axios.post(`${API_URL}/admin/quotas`, payload);
    return response.data;
  }
);

export const fetchAuditLog = createAsyncThunk(
  "admin/fetchAuditLog",
  async ({ userId, action, hours, limit } = {}) => {
    const params = new URLSearchParams();
    if (userId) params.append("user_id", userId);
    if (action) params.append("action", action);
    if (hours) params.append("hours", hours);
    if (limit) params.append("limit", limit);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const response = await axios.get(`${API_URL}/admin/audit${qs}`);
    return response.data;
  }
);

const adminSlice = createSlice({
  name: "admin",
  initialState: {
    users: [],
    teams: [],
    quotas: null,
    permissions: null,
    auditLog: [],
    status: "idle",
    error: null,
  },
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(fetchUsers.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchUsers.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.users = action.payload?.users ?? action.payload ?? [];
      })
      .addCase(fetchUsers.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(fetchTeams.fulfilled, (state, action) => {
        state.teams = action.payload?.teams ?? action.payload ?? [];
      })
      .addCase(fetchQuotas.fulfilled, (state, action) => {
        state.quotas = action.payload;
      })
      .addCase(fetchUserPermissions.fulfilled, (state, action) => {
        state.permissions = action.payload;
      })
      .addCase(fetchAuditLog.fulfilled, (state, action) => {
        state.auditLog = action.payload?.audit_log ?? action.payload ?? [];
      });
  },
});

export default adminSlice.reducer;
