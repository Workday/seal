# LLM Evaluation Platform: Tenant-Based Architecture Implementation Guide

## Overview
This guide outlines the implementation plan for adding tenant-based deployment and asset sharing capabilities to the LLM evaluation platform, leveraging Databricks Apps authentication and group-based access control.

## Current Architecture Analysis

### Technology Stack
- **Frontend**: React 19 + Vite + Redux Toolkit + Material-UI
- **Backend**: FastAPI (Python)
- **Database**: MongoDB
- **Authentication**: Databricks Apps
- **Infrastructure**: Databricks workspace integration

### Current Limitations
- No tenant isolation in data models
- Global state management without user context
- Hardcoded user references in evaluations
- No access control for collections/evaluations/reports
- Direct API calls without tenant scoping

## Implementation Plan

### Phase 1: Foundation & Backend Changes

#### 1.1 Databricks Context Integration

**File: `frontend/app.py`**

Add Databricks user context extraction:

```python
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.iam import User, Group
from fastapi import Request, Depends, HTTPException

def get_user_context(request: Request):
    """Extract user context from Databricks Apps headers"""
    user_id = request.headers.get("X-Databricks-User-ID")
    user_email = request.headers.get("X-Databricks-User-Email") 
    user_groups = request.headers.get("X-Databricks-User-Groups", "").split(",")
    
    return {
        "user_id": user_id,
        "email": user_email,
        "groups": user_groups,
        "tenant": extract_tenant_from_groups(user_groups),
        "teams": get_user_teams(user_groups),
        "is_admin": any(g.endswith('-tenant-admin') for g in user_groups)
    }

def extract_tenant_from_groups(groups):
    """Extract tenant from Databricks group names"""
    for group in groups:
        if '-tenant-admin' in group or '-tenant-users' in group:
            return group.split('-')[0]  # Extract 'acme' from 'acme-tenant-admin'
    return None

def get_user_teams(groups):
    """Extract team memberships from groups"""
    teams = []
    for group in groups:
        if '-team' in group and not group.endswith('-tenant-admin'):
            parts = group.split('-')
            if len(parts) >= 2:
                teams.append(parts[1])  # Extract 'hr' from 'acme-hr-team'
    return teams

def get_tenant_context(request: Request):
    """Dependency for tenant-aware endpoints"""
    user_context = get_user_context(request)
    if not user_context['tenant']:
        raise HTTPException(status_code=403, detail="No tenant access")
    return user_context
```

#### 1.2 Database Schema Updates

**MongoDB Collections Enhancement:**

```python
# Collection schema update
collection_schema = {
    "_id": ObjectId,
    "collection_id": str,
    "tenant": str,                    # NEW: tenant identifier
    "created_by_email": str,          # NEW: creator's email
    "created_by_groups": list,        # NEW: creator's groups at creation
    "team_access": list,              # NEW: ["hr", "finance"]
    "access_level": str,              # NEW: "private"|"team"|"tenant"
    "shared_with_teams": list,        # NEW: specific teams with access
    "file_timestamp": datetime,       # EXISTING
    "file_id": str,                   # EXISTING
    "flag": str                       # EXISTING
}

# Evaluation schema update
evaluation_schema = {
    "_id": ObjectId,
    "evaluation_name": str,
    "tenant": str,                    # NEW: tenant identifier
    "created_by_email": str,          # NEW: replace hardcoded user
    "created_by_groups": list,        # NEW: creator's groups
    "team_access": list,              # NEW: team access list
    "connection": str,                # EXISTING
    "question_set_id": str,           # EXISTING
    "creation_date": datetime,        # EXISTING
    "access_level": str,              # NEW: sharing level
    "shared_with_teams": list         # NEW: shared teams
}

# Asset sharing schema (new collection)
asset_sharing_schema = {
    "_id": ObjectId,
    "asset_id": str,                  # Reference to asset
    "asset_type": str,                # "collection"|"evaluation"|"suite"
    "tenant": str,                    # Owner tenant
    "shared_by_email": str,           # Who shared it
    "shared_with_type": str,          # "user"|"team"|"tenant"
    "shared_with_id": str,            # ID of user/team/tenant
    "permissions": list,              # ["read", "write", "admin"]
    "created_at": datetime,
    "expires_at": datetime            # Optional expiration
}
```

#### 1.3 Updated API Endpoints

**File: `frontend/app.py` - Modify existing endpoints:**

```python
@app.get("/user/context")
async def get_user_context_endpoint(context: dict = Depends(get_tenant_context)):
    """New endpoint to provide user context to frontend"""
    return {
        "user": {"email": context["email"], "id": context["user_id"]},
        "tenant": context["tenant"],
        "teams": context["teams"],
        "groups": context["groups"],
        "is_admin": context["is_admin"]
    }

@app.get("/get_collection")
async def get_collections(context: dict = Depends(get_tenant_context)):
    """Updated to include tenant filtering"""
    # Filter collections based on user access
    collections = mongo_collection.find({
        "$or": [
            {"tenant": context["tenant"], "created_by_email": context["email"]},  # Own assets
            {"tenant": context["tenant"], "access_level": "tenant"},              # Tenant-shared
            {"tenant": context["tenant"], "shared_with_teams": {"$in": context["teams"]}}, # Team-shared
            {"tenant": context["tenant"], "access_level": "team", "team_access": {"$in": context["teams"]}} # Team assets
        ]
    })
    return list(collections)

@app.post("/upload_collection")
async def upload_collection(
    collectionName: str = Form(...),
    files: List[UploadFile] = File(...),
    context: dict = Depends(get_tenant_context)
):
    """Updated to include tenant context"""
    # ... existing file processing logic ...
    
    # Enhanced metadata
    collection_data = {
        "collection_id": collectionName,
        "tenant": context["tenant"],
        "created_by_email": context["email"],
        "created_by_groups": context["groups"],
        "team_access": context["teams"],
        "access_level": "private",  # Default to private
        "shared_with_teams": [],
        "file_timestamp": datetime.now(),
        "file_id": file_id,
        "flag": "regular"
    }
    
    # Insert with tenant context
    mongo_collection.insert_one(collection_data)
    return {"status": 200, "message": "Collection uploaded successfully"}

@app.post("/share/{asset_type}/{asset_id}")
async def share_asset(
    asset_type: str,
    asset_id: str,
    share_request: dict = Body(...),
    context: dict = Depends(get_tenant_context)
):
    """New endpoint for sharing assets"""
    # Validate asset exists and user can share it
    collection_name = f"{asset_type}_collection" if asset_type != "collection" else "collections"
    asset = mongo_db[collection_name].find_one({
        "_id": ObjectId(asset_id),
        "tenant": context["tenant"]
    })
    
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found or no permission")
    
    # Update sharing settings
    mongo_db[collection_name].update_one(
        {"_id": ObjectId(asset_id)},
        {"$set": {
            "access_level": share_request["level"],
            "shared_with_teams": share_request.get("teams", [])
        }}
    )
    
    # Log sharing action
    mongo_db["asset_sharing"].insert_one({
        "asset_id": asset_id,
        "asset_type": asset_type,
        "tenant": context["tenant"],
        "shared_by_email": context["email"],
        "shared_with_teams": share_request.get("teams", []),
        "access_level": share_request["level"],
        "created_at": datetime.now()
    })
    
    return {"status": "success", "message": "Asset shared successfully"}
```

### Phase 2: Frontend State Management

#### 2.1 Create Authentication Slice

**New File: `src/Redux/Slice/AuthSlice.js`**

```javascript
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchUserContext = createAsyncThunk(
  "auth/fetchContext",
  async () => {
    const res = await axios.get(`${API_URL}/user/context`);
    return res.data;
  }
);

export const shareAsset = createAsyncThunk(
  "auth/shareAsset",
  async ({ assetType, assetId, level, teams }) => {
    const res = await axios.post(`${API_URL}/share/${assetType}/${assetId}`, {
      level,
      teams
    });
    return res.data;
  }
);

const authSlice = createSlice({
  name: "auth",
  initialState: {
    user: null,
    tenant: null,
    teams: [],
    groups: [],
    isAdmin: false,
    loading: false,
    error: null
  },
  reducers: {
    clearAuth: (state) => {
      state.user = null;
      state.tenant = null;
      state.teams = [];
      state.groups = [];
      state.isAdmin = false;
    }
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchUserContext.pending, (state) => {
        state.loading = true;
      })
      .addCase(fetchUserContext.fulfilled, (state, action) => {
        state.loading = false;
        state.user = action.payload.user;
        state.tenant = action.payload.tenant;
        state.teams = action.payload.teams;
        state.groups = action.payload.groups;
        state.isAdmin = action.payload.is_admin;
      })
      .addCase(fetchUserContext.rejected, (state, action) => {
        state.loading = false;
        state.error = action.error.message;
      });
  }
});

export const { clearAuth } = authSlice.actions;
export default authSlice.reducer;
```

#### 2.2 Update Redux Store

**File: `src/Redux/Store/index.js`**

```javascript
import { configureStore } from '@reduxjs/toolkit';
import navSlice from '../Slice/Navslice'; 
import dataStoreSlice from '../Slice/DatastoreSlice'; 
import treeMapSlice from '../Slice/Treemap'; 
import excelsheetSlice from '../Slice/ExcelsheetSlice'; 
import evaluationSlice from '../Slice/EvalStudioSlice'; 
import reportSlice from '../Slice/ReportSlice';
import authSlice from '../Slice/AuthSlice'; // NEW

const store = configureStore({
  reducer: {
    auth: authSlice,        // NEW
    nav: navSlice, 
    collection: dataStoreSlice,
    treeMap: treeMapSlice,
    excelsheet: excelsheetSlice,
    evaluation: evaluationSlice,
    report: reportSlice,
  },
});

export default store;
```

#### 2.3 Update DataStore Slice

**File: `src/Redux/Slice/DatastoreSlice.js`**

```javascript
// Add tenant context to async thunks
export const fetchCollections = createAsyncThunk(
  "collection/fetch",
  async (_, { getState }) => {
    const { auth: { tenant, user } } = getState();
    if (!tenant) throw new Error("No tenant context");
    
    let res = await axios.get(`${API_URL}/get_collection`, {
      headers: { 
        'X-Tenant': tenant, 
        'X-User-Email': user?.email 
      }
    });
    return res.data;
  }
);

export const addCollections = createAsyncThunk(
  "collection/add",
  async (items, { getState }) => {
    const { auth: { tenant, user } } = getState();
    const res = await axios.post(`${API_URL}/upload_collection`, items, {
      headers: { 
        'X-Tenant': tenant, 
        'X-User-Email': user?.email 
      }
    });
    return res;
  }
);

// Update generateQna to include tenant context
export const generateQna = createAsyncThunk(
  "collection/generateQna",
  async (notebookParams, { rejectWithValue, getState }) => {
    try {
      const { auth: { tenant, user } } = getState();
      const payload = {
        notebook_params: {
          ...notebookParams,
          tenant: tenant,
          created_by: user?.email
        },
      };
      const res = await axios.post(`${API_URL}/qna_generation`, payload, {
        headers: {
          "Content-Type": "application/json",
          'X-Tenant': tenant,
          'X-User-Email': user?.email
        },
      });
      return res;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);
```

### Phase 3: Frontend Component Updates

#### 3.1 Update Main App Component

**File: `src/App.jsx`**

```javascript
import { Route, Routes } from "react-router-dom";
import { Container, CircularProgress, Box } from "@mui/material";
import { useEffect } from "react";
import { useDispatch, useSelector } from "react-redux";
import NavBar from "./Components/Navbar";
import Review from "./Components/GroundTruth/Review";
import DataStudio from "./Components/DataStudio";
import ConnectionTest from "./Components/EvalStudio/EvalTargetSystem";
import EvalStudio from "./Components/EvalStudio/EvalStudio";
import Report from "./Components/Report";
import { fetchUserContext } from "./Redux/Slice/AuthSlice";

function App() {
  const dispatch = useDispatch();
  const { user, tenant, loading } = useSelector((state) => state.auth);

  useEffect(() => {
    dispatch(fetchUserContext());
  }, [dispatch]);

  if (loading) {
    return (
      <Box display="flex" justifyContent="center" alignItems="center" height="100vh">
        <CircularProgress />
      </Box>
    );
  }

  if (!tenant) {
    return (
      <Box display="flex" justifyContent="center" alignItems="center" height="100vh">
        <div>No tenant access. Please contact your administrator.</div>
      </Box>
    );
  }

  return (
    <div className="App">
      <NavBar />
      <Container maxWidth="xl">
        <Routes>
          <Route path="/" element={<DataStudio />} />
          <Route path="/ground-truth" element={<Review />} />
          <Route path="/eval-target-system" element={<ConnectionTest />} />
          <Route path="/eval-studio" element={<EvalStudio />} />
          <Route path="/report" element={<Report />} />
        </Routes>
      </Container>
    </div>
  );
}

export default App;
```

#### 3.2 Update Navigation Bar

**File: `src/Components/Navbar.jsx`**

```javascript
import React, { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useDispatch, useSelector } from 'react-redux';  
import { addActiveItem, resetActiveItem } from "../Redux/Slice/Navslice"; 
import { 
  Button, 
  Drawer, 
  IconButton, 
  Box, 
  Typography,
  Chip,
  Avatar,
  Menu,
  MenuItem
} from "@mui/material";
import MenuIcon from "@mui/icons-material/Menu";
import CloseIcon from "@mui/icons-material/Close";
import AccountCircleIcon from "@mui/icons-material/AccountCircle";
import logo from "../assets/images/logo.png";
import "../assets/css/Navbar.css";

const drawerWidth = 260;

export default function NavBar() {
  const dispatch = useDispatch();
  const location = useLocation();
  const currentPath = location.pathname;
  
  const activeItems = useSelector((state) => state.nav.activeItems);
  const { user, tenant, teams, isAdmin } = useSelector((state) => state.auth);
  
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [anchorEl, setAnchorEl] = useState(null);

  const navigate = useNavigate();

  const pages = [
    { key: "data-store", text: "Data Store", path: "/" },
    { key: "ground-truth", text: "Ground Truth", path: "/ground-truth" },
    { key: "eval-studio", text: "Eval Studio", path: "/eval-studio" },
    { key: "report", text: "Report", path: "/report" },
  ];

  useEffect(() => {
    if (!activeItems.includes(currentPath)) {
      dispatch(addActiveItem(currentPath)); 
    }
  }, [location.pathname, dispatch, activeItems]);

  const handleSelectClick = (path) => {
    navigate(path);
    if (!activeItems.includes(path)) {
      dispatch(addActiveItem(path)); 
    }
  };

  const toggleDrawer = (open) => {
    setDrawerOpen(open);
  };

  const handleUserMenuClick = (event) => {
    setAnchorEl(event.currentTarget);
  };

  const handleUserMenuClose = () => {
    setAnchorEl(null);
  };

  return (
    <Box>
      <Box className="justify-between items-center shadow-lg w-full p-[15px] hidden lg:flex">
        <Box className="flex ps-1 items-center">
          <Box className="bg-white">
            <img src={logo} alt="logo" height={50} width={110} />
          </Box>
          {/* Tenant and Team Info */}
          <Box className="ml-4">
            <Chip 
              label={`Tenant: ${tenant}`} 
              variant="outlined" 
              size="small" 
              className="mr-2"
            />
            {teams.length > 0 && (
              <Chip 
                label={`Teams: ${teams.join(', ')}`} 
                variant="outlined" 
                size="small"
                color="secondary"
              />
            )}
          </Box>
        </Box>
        
        <Box className="flex items-center">
          {/* Navigation Pages */}
          <Box>
            {pages.map((page) => (
              <Button
                key={page?.key}
                onClick={() => handleSelectClick(page.path)}
                className="!mr-3 !capitalize !text-[16px]"
                sx={{
                  borderBottom:
                    currentPath === page?.path ? "2px solid #1976d2" : "transparent",
                  borderRadius: 0,
                  color: currentPath === page?.path ? "#1976d2" : activeItems.includes(page.path) ? "black" : "gray",
                  fontWeight: currentPath === page?.path ? "bold" : "normal",
                  pointerEvents: activeItems.includes(page.path) ? 'auto' : 'none', 
                }}
              >
                {page?.text}
              </Button>
            ))}
          </Box>
          
          {/* User Menu */}
          <IconButton onClick={handleUserMenuClick} className="ml-4">
            <Avatar>
              <AccountCircleIcon />
            </Avatar>
          </IconButton>
          
          <Menu
            anchorEl={anchorEl}
            open={Boolean(anchorEl)}
            onClose={handleUserMenuClose}
          >
            <MenuItem disabled>
              <Typography variant="body2">
                {user?.email}
              </Typography>
            </MenuItem>
            <MenuItem disabled>
              <Typography variant="body2">
                {isAdmin ? 'Admin' : 'User'}
              </Typography>
            </MenuItem>
            <MenuItem onClick={handleUserMenuClose}>
              Settings
            </MenuItem>
          </Menu>
        </Box>
      </Box>

      {/* Mobile Navigation - Similar structure with tenant info */}
      <Box className="lg:hidden">
        <Box className="flex justify-between items-center shadow-lg w-full p-[15px]">
          <Box className="flex ps-1">
            <Box className="bg-white">
              <img src={logo} alt="logo" height={50} width={110} />
            </Box>
          </Box>
          <IconButton edge="end" onClick={() => toggleDrawer(true)}>
            <MenuIcon />
          </IconButton>
        </Box>
      </Box>

      {/* Mobile Drawer */}
      <Drawer
        anchor="right"
        open={drawerOpen}
        onClose={() => toggleDrawer(false)}
        sx={{
          "& .MuiDrawer-paper": {
            width: drawerWidth,
            backgroundColor: "#fff",
            padding: "20px",
          },
        }}
      >
        <Box sx={{ display: "flex", justifyContent: "flex-end" }}>
          <IconButton onClick={() => toggleDrawer(false)}>
            <CloseIcon />
          </IconButton>
        </Box>
        
        {/* Tenant Info in Mobile */}
        <Box className="mb-4">
          <Typography variant="body2" className="mb-2">
            Tenant: {tenant}
          </Typography>
          {teams.length > 0 && (
            <Typography variant="body2">
              Teams: {teams.join(', ')}
            </Typography>
          )}
        </Box>
        
        <Box>
          {pages.map((page) => (
            <Button
              key={page?.key}
              onClick={() => handleSelectClick(page.path)}
              fullWidth
              className="!capitalize !text-[16px] !justify-start"
              sx={{
                borderRadius: 0,
                borderBottom: currentPath === page?.path ? "2px solid #1976d2" : "transparent",
                color: currentPath === page?.path ? "#1976d2" : activeItems.includes(page.path) ? "black" : "gray",
                fontWeight: currentPath === page?.path ? "bold" : "normal",
                marginBottom: 1,
                pointerEvents: activeItems.includes(page.path) ? 'auto' : 'none',
              }}
            >
              {page?.text}
            </Button>
          ))}
        </Box>
      </Drawer>
    </Box>
  );
}
```

#### 3.3 Update DataStudio Component

**File: `src/Components/DataStudio.jsx`**

Key changes needed:

```javascript
// Add imports
import { useSelector } from "react-redux";
import ShareIcon from "@mui/icons-material/Share";

// Update component logic
const DataStudio = () => {
  const navigate = useNavigate();
  const dispatch = useDispatch();
  
  // Get auth context
  const { tenant, teams, user, isAdmin } = useSelector((state) => state.auth);
  const collectionList = useSelector((state) => state.collection.list);
  
  // ... existing state variables ...
  const [shareModalOpen, setShareModalOpen] = useState(false);
  const [selectedCollection, setSelectedCollection] = useState(null);

  // Update useEffect to depend on tenant
  useEffect(() => {
    if (tenant) {
      dispatch(fetchCollections());
    }
  }, [tenant, dispatch]);

  // Filter collections based on user access (optional client-side filtering)
  const FilterdCollection = collectionList?.filter((file) => {
    const matchesSearch = file?.collection_id?.toLowerCase()?.includes(searchQuery?.toLowerCase());
    const hasAccess = file.tenant === tenant || 
                     file.shared_with_teams?.some(team => teams.includes(team)) ||
                     (file.access_level === "tenant" && file.tenant === tenant);
    return matchesSearch && hasAccess;
  }).sort((a, b) => new Date(b.file_timestamp) - new Date(a.file_timestamp));

  // Add share functionality
  const handleShareCollection = (collection) => {
    setSelectedCollection(collection);
    setShareModalOpen(true);
  };

  // Update table cells to include sharing
  // In the TableBody section, add share button:
  <TableCell
    component="th"
    scope="row"
    className="!text-base cursor-pointer w-full !flex justify-center items-center"
  >
    <EditIcon
      data-testid="editCollection"
      className="mx-2"
      onClick={(e) => {
        e.stopPropagation();
        setFileList(file);
        setOpenFileList(true);
      }}
    />
    <ShareIcon
      className="mx-2 text-blue-500"
      onClick={(e) => {
        e.stopPropagation();
        handleShareCollection(file);
      }}
    />
    <Button
      data-testid="viewCollection"
      variant="outlined"
      onClick={(e) => handleCollectionView(e, file)}
    >
      View
    </Button>
  </TableCell>

  // Add to return statement before closing </Box>
  {shareModalOpen && (
    <ShareCollectionModal
      collection={selectedCollection}
      open={shareModalOpen}
      onClose={() => {
        setShareModalOpen(false);
        setSelectedCollection(null);
      }}
    />
  )}
};
```

#### 3.4 Create Share Collection Modal

**New File: `src/Components/Modal/ShareCollectionModal.jsx`**

```javascript
import React, { useState } from "react";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Checkbox,
  ListItemText,
  Typography,
  Box,
  Chip
} from "@mui/material";
import { useSelector, useDispatch } from "react-redux";
import { shareAsset } from "../../Redux/Slice/AuthSlice";
import { fetchCollections } from "../../Redux/Slice/DatastoreSlice";
import useToast from "../../utils/useToast";

const ShareCollectionModal = ({ collection, open, onClose }) => {
  const dispatch = useDispatch();
  const { teams, tenant } = useSelector((state) => state.auth);
  const showToast = useToast();
  
  const [shareLevel, setShareLevel] = useState(collection?.access_level || "private");
  const [selectedTeams, setSelectedTeams] = useState(collection?.shared_with_teams || []);
  const [loading, setLoading] = useState(false);

  const handleShare = async () => {
    setLoading(true);
    try {
      const result = await dispatch(shareAsset({
        assetType: "collection",
        assetId: collection._id,
        level: shareLevel,
        teams: shareLevel === "team" ? selectedTeams : []
      }));

      if (result.payload.status === "success") {
        showToast("success", "Collection shared successfully");
        dispatch(fetchCollections()); // Refresh collections
        onClose();
      }
    } catch (error) {
      showToast("error", "Failed to share collection");
    } finally {
      setLoading(false);
    }
  };

  const handleTeamSelection = (event) => {
    const value = event.target.value;
    setSelectedTeams(typeof value === 'string' ? value.split(',') : value);
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        Share Collection: {collection?.collection_id}
      </DialogTitle>
      
      <DialogContent>
        <Box sx={{ mb: 2 }}>
          <Typography variant="body2" color="textSecondary">
            Current tenant: {tenant}
          </Typography>
        </Box>

        <FormControl fullWidth margin="normal">
          <InputLabel>Share Level</InputLabel>
          <Select
            value={shareLevel}
            onChange={(e) => setShareLevel(e.target.value)}
            label="Share Level"
          >
            <MenuItem value="private">
              <Box>
                <Typography>Private</Typography>
                <Typography variant="caption" color="textSecondary">
                  Only you can access
                </Typography>
              </Box>
            </MenuItem>
            <MenuItem value="team">
              <Box>
                <Typography>Specific Teams</Typography>
                <Typography variant="caption" color="textSecondary">
                  Share with selected teams only
                </Typography>
              </Box>
            </MenuItem>
            <MenuItem value="tenant">
              <Box>
                <Typography>All Tenant Users</Typography>
                <Typography variant="caption" color="textSecondary">
                  All users in {tenant} can access
                </Typography>
              </Box>
            </MenuItem>
          </Select>
        </FormControl>

        {shareLevel === "team" && (
          <FormControl fullWidth margin="normal">
            <InputLabel>Select Teams</InputLabel>
            <Select
              multiple
              value={selectedTeams}
              onChange={handleTeamSelection}
              renderValue={(selected) => (
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                  {selected.map((team) => (
                    <Chip key={team} label={team} size="small" />
                  ))}
                </Box>
              )}
            >
              {teams.map((team) => (
                <MenuItem key={team} value={team}>
                  <Checkbox checked={selectedTeams.indexOf(team) > -1} />
                  <ListItemText primary={team} />
                </MenuItem>
              ))}
            </Select>
            {selectedTeams.length === 0 && shareLevel === "team" && (
              <Typography variant="caption" color="error">
                Please select at least one team
              </Typography>
            )}
          </FormControl>
        )}

        <Box sx={{ mt: 2, p: 2, bgcolor: "grey.100", borderRadius: 1 }}>
          <Typography variant="subtitle2" gutterBottom>
            Current Access:
          </Typography>
          <Typography variant="body2">
            Level: {collection?.access_level || "private"}
          </Typography>
          {collection?.shared_with_teams?.length > 0 && (
            <Typography variant="body2">
              Shared with: {collection.shared_with_teams.join(", ")}
            </Typography>
          )}
        </Box>
      </DialogContent>

      <DialogActions>
        <Button onClick={onClose} disabled={loading}>
          Cancel
        </Button>
        <Button 
          onClick={handleShare} 
          variant="contained"
          disabled={loading || (shareLevel === "team" && selectedTeams.length === 0)}
        >
          {loading ? "Sharing..." : "Share"}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default ShareCollectionModal;
```

#### 3.5 Update EvalStudio Component

**File: `src/Components/EvalStudio/EvalStudio.jsx`**

Key changes:

```javascript
// Update line 127 to include tenant context
const handleAddEvaluation = async () => {
  // ... validation logic ...

  const { user, tenant } = useSelector((state) => state.auth);
  
  const payload = {
    connection: selectedConnection,
    evaluation_name: evaluationName,
    user_name: user?.email,  // Use dynamic user instead of hardcoded
    question_set_id: questionSets,
    tenant: tenant,          // Add tenant context
    created_by_email: user?.email,
    team_access: teams,      // Add team access
    access_level: "private"  // Default access level
  };
  
  const res = await dispatch(saveEvaluation(payload));
  // ... rest of the function
};
```

### Phase 4: Configuration & Environment

#### 4.1 Environment Variables

**File: `.env` (for development)**

```env
VITE_API_URL=http://localhost:8000/api/v1
VITE_ENABLE_MULTI_TENANT=true
VITE_DEFAULT_TENANT=acme
VITE_DATABRICKS_WORKSPACE_URL=https://your-workspace.cloud.databricks.com
```

#### 4.2 Update Configuration

**File: `config.py`**

```python
import os

# Existing configuration...

# Multi-tenant configuration
ENABLE_MULTI_TENANT = os.getenv("ENABLE_MULTI_TENANT", "true").lower() == "true"
DEFAULT_TENANT = os.getenv("DEFAULT_TENANT", "acme")

# Database configuration for multi-tenancy
# Option 1: Separate databases per tenant
def get_database_name(tenant):
    if ENABLE_MULTI_TENANT:
        return f'seal_{tenant}'
    return database_name

# Option 2: Single database with tenant isolation (recommended)
database_name = 'seal_platform'

# Databricks groups configuration
TENANT_GROUP_PATTERN = r"^(\w+)-tenant-(admin|users)$"
TEAM_GROUP_PATTERN = r"^(\w+)-(\w+)-team$"

# Asset sharing defaults
DEFAULT_ASSET_ACCESS = "private"
MAX_TEAMS_PER_SHARE = 10
ASSET_SHARE_EXPIRY_DAYS = 90  # Optional expiration
```

### Phase 5: Database Migration & Setup

#### 5.1 Database Migration Script

**New File: `migrations/add_tenant_support.py`**

```python
from pymongo import MongoClient
from datetime import datetime
import os

# Connect to MongoDB
mongo_uri = os.getenv("MONGO_URI")
client = MongoClient(mongo_uri)
db = client['seal_platform']

def migrate_collections():
    """Add tenant fields to existing collections"""
    
    # Default values for existing data
    default_tenant = "acme"  # Adjust based on your needs
    default_user = "system@example.com"
    
    # Update collections
    collections_result = db.collections.update_many(
        {"tenant": {"$exists": False}},
        {
            "$set": {
                "tenant": default_tenant,
                "created_by_email": default_user,
                "created_by_groups": [f"{default_tenant}-tenant-users"],
                "team_access": [],
                "access_level": "private",
                "shared_with_teams": []
            }
        }
    )
    
    print(f"Updated {collections_result.modified_count} collections")
    
    # Update evaluations
    evaluations_result = db.eval_collection.update_many(
        {"tenant": {"$exists": False}},
        {
            "$set": {
                "tenant": default_tenant,
                "created_by_email": default_user,
                "created_by_groups": [f"{default_tenant}-tenant-users"],
                "team_access": [],
                "access_level": "private",
                "shared_with_teams": []
            }
        }
    )
    
    print(f"Updated {evaluations_result.modified_count} evaluations")
    
    # Create indexes for efficient querying
    db.collections.create_index([("tenant", 1), ("access_level", 1)])
    db.collections.create_index([("tenant", 1), ("shared_with_teams", 1)])
    db.eval_collection.create_index([("tenant", 1), ("access_level", 1)])
    db.eval_collection.create_index([("tenant", 1), ("shared_with_teams", 1)])
    
    print("Created indexes for tenant queries")
    
    # Create asset sharing collection
    db.create_collection("asset_sharing")
    db.asset_sharing.create_index([("asset_id", 1), ("asset_type", 1)])
    db.asset_sharing.create_index([("tenant", 1), ("shared_with_type", 1)])
    
    print("Created asset_sharing collection")

if __name__ == "__main__":
    migrate_collections()
    print("Migration completed successfully!")
```

### Phase 6: Testing & Validation

#### 6.1 Component Tests Updates

**File: `src/Components/DataStudio.test.jsx`**

```javascript
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { BrowserRouter } from 'react-router-dom';
import { configureStore } from '@reduxjs/toolkit';
import DataStudio from './DataStudio';
import authSlice from '../Redux/Slice/AuthSlice';
import dataStoreSlice from '../Redux/Slice/DatastoreSlice';

// Mock store with tenant context
const createMockStore = (initialState) => {
  return configureStore({
    reducer: {
      auth: authSlice,
      collection: dataStoreSlice,
      // ... other slices
    },
    preloadedState: initialState
  });
};

const mockAuthState = {
  auth: {
    user: { email: 'test@example.com', id: '123' },
    tenant: 'acme',
    teams: ['hr', 'finance'],
    groups: ['acme-tenant-users', 'acme-hr-team'],
    isAdmin: false,
    loading: false,
    error: null
  },
  collection: {
    list: [
      {
        _id: '1',
        collection_id: 'test-collection',
        tenant: 'acme',
        created_by_email: 'test@example.com',
        access_level: 'private',
        shared_with_teams: []
      }
    ],
    loading: false,
    error: null
  }
};

describe('DataStudio with Tenant Support', () => {
  const renderWithProviders = (initialState = mockAuthState) => {
    const store = createMockStore(initialState);
    return render(
      <Provider store={store}>
        <BrowserRouter>
          <DataStudio />
        </BrowserRouter>
      </Provider>
    );
  };

  test('renders with tenant context', async () => {
    renderWithProviders();
    
    // Should display collections for the user's tenant
    await waitFor(() => {
      expect(screen.getByText('test-collection')).toBeInTheDocument();
    });
  });

  test('share button appears for collections', async () => {
    renderWithProviders();
    
    await waitFor(() => {
      const shareButtons = screen.getAllByLabelText(/share/i);
      expect(shareButtons.length).toBeGreaterThan(0);
    });
  });

  test('filters collections by tenant', () => {
    const stateWithMultiTenantData = {
      ...mockAuthState,
      collection: {
        ...mockAuthState.collection,
        list: [
          ...mockAuthState.collection.list,
          {
            _id: '2',
            collection_id: 'other-tenant-collection',
            tenant: 'other-company',
            created_by_email: 'other.example.invalid',
            access_level: 'private',
            shared_with_teams: []
          }
        ]
      }
    };

    renderWithProviders(stateWithMultiTenantData);

    // Should only show collections for current tenant
    expect(screen.getByText('test-collection')).toBeInTheDocument();
    expect(screen.queryByText('other-tenant-collection')).not.toBeInTheDocument();
  });
});
```

### Phase 7: Deployment & Databricks Apps Configuration

#### 7.1 Databricks App Configuration

**File: `databricks.yml`**

```yaml
bundle:
  name: seal-eval-platform

resources:
  apps:
    seal_eval_app:
      name: "SEAL Evaluation Platform"
      description: "LLM Evaluation Platform with Multi-tenant Support"
      
      # Source code configuration
      source_code_path: ./frontend
      
      # App configuration
      config:
        # Environment variables passed to the app
        env:
          - name: VITE_API_URL
            value: ${bundle.target}://api/v1
          - name: VITE_ENABLE_MULTI_TENANT
            value: "true"
          - name: VITE_DEFAULT_TENANT
            value: "acme"
      
      # Resource requirements
      compute:
        size: "SMALL"  # Adjust based on needs
        
      # Permissions - Define which Databricks groups can access the app
      permissions:
        - group_name: "acme-tenant-admin"
          permission_level: "CAN_USE"
        - group_name: "acme-tenant-users" 
          permission_level: "CAN_USE"
        - group_name: "acme-hr-team"
          permission_level: "CAN_USE"
        - group_name: "acme-finance-team"
          permission_level: "CAN_USE"

targets:
  development:
    mode: development
    workspace:
      host: https://your-workspace.cloud.databricks.com
      
  production:
    mode: production  
    workspace:
      host: https://your-workspace.cloud.databricks.com
```

#### 7.2 Deployment Script

**File: `deploy.sh`**

```bash
#!/bin/bash

# SEAL Evaluation Platform Deployment Script

set -e

echo "🚀 Starting SEAL Evaluation Platform Deployment"

# Check if databricks CLI is installed
if ! command -v databricks &> /dev/null; then
    echo "❌ Databricks CLI is not installed. Please install it first."
    exit 1
fi

# Check if logged in to Databricks
if ! databricks current-user me &> /dev/null; then
    echo "❌ Not logged in to Databricks. Please run 'databricks configure' first."
    exit 1
fi

# Build frontend
echo "📦 Building frontend..."
cd frontend
npm install
npm run build

# Run database migration
echo "🗄️ Running database migration..."
python migrations/add_tenant_support.py

# Deploy to Databricks
echo "☁️ Deploying to Databricks..."
cd ..
databricks bundle deploy --target ${1:-development}

# Validate deployment
echo "✅ Validating deployment..."
databricks bundle run validate_deployment --target ${1:-development}

echo "🎉 Deployment completed successfully!"
echo "📋 Next steps:"
echo "  1. Configure Databricks groups for tenant access"
echo "  2. Test tenant isolation with different user groups"
echo "  3. Verify asset sharing functionality"
echo "  4. Monitor application logs for any issues"
```

## Security Considerations

### Access Control Matrix

| Databricks Group | Access Level | Can Share With | Permissions |
|-----------------|-------------|----------------|-------------|
| `{tenant}-tenant-admin` | Full tenant access | Any team/tenant | Read, Write, Admin, Share |
| `{tenant}-tenant-users` | Tenant read access | Own teams only | Read |
| `{tenant}-{team}-team` | Team assets | Same team only | Read, Write |
| `{tenant}-{team}-lead` | Team management | Team + other teams | Read, Write, Share |

### Data Isolation Checklist

- [ ] All database queries include tenant filtering
- [ ] API endpoints validate tenant membership
- [ ] Frontend components respect tenant context
- [ ] Cross-tenant data leakage prevention implemented
- [ ] Asset sharing restricted to tenant boundaries
- [ ] Audit logging for all sharing actions
- [ ] Group membership changes sync automatically

## Monitoring & Maintenance

### Key Metrics to Monitor

1. **Tenant Isolation**
   - Cross-tenant data access attempts
   - Failed permission checks
   - Unauthorized sharing attempts

2. **Performance**
   - Query performance with tenant filters
   - Asset sharing latency
   - User authentication time

3. **Usage**
   - Assets shared per tenant
   - Team collaboration patterns
   - Admin actions frequency

### Maintenance Tasks

- **Daily**: Monitor error logs for permission issues
- **Weekly**: Review sharing patterns and cleanup expired shares
- **Monthly**: Audit group memberships and access patterns
- **Quarterly**: Review and optimize database indexes

## Implementation Timeline

| Phase | Duration | Tasks |
|-------|----------|-------|
| Phase 1 | 1-2 weeks | Backend foundation, API updates |
| Phase 2 | 1 week | Frontend state management |
| Phase 3 | 2-3 weeks | Component updates, sharing UI |
| Phase 4 | 1 week | Configuration, environment setup |
| Phase 5 | 1 week | Database migration, testing |
| Phase 6 | 1-2 weeks | Integration testing, validation |
| Phase 7 | 1 week | Deployment, monitoring setup |

**Total Estimated Timeline: 8-11 weeks**

## Conclusion

This implementation provides a comprehensive multi-tenant architecture that leverages Databricks Apps' authentication system while adding robust tenant isolation and asset sharing capabilities. The solution maintains backward compatibility while significantly enhancing the platform's enterprise readiness for multi-tenant deployment scenarios.