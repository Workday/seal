import React, { useEffect, useRef, useState } from "react";
import { ResponsiveTreeMap } from "@nivo/treemap";
import { Box, TextField } from "@mui/material";
import CommonModel from "../Modal/CommonModel";
import { useDispatch, useSelector } from "react-redux";
import {
  feedbackTreeMapData,
  fetchTreeMapData,
} from "../../Redux/Slice/Treemap";
import PropTypes from "prop-types";

// Helper: recursively find a node by name
const findNodeByName = (node, name) => {
  if (node.name === name) return node;
  if (node.children) {
    for (let child of node.children) {
      const found = findNodeByName(child, name);
      if (found) return found;
    }
  }
  return null;
};

// Helper: recursively update a node by name
const updateTreeNode = (node, nodeName, updates) => {
  if (node.name === nodeName) {
    return { ...node, ...updates };
  }

  if (node.children) {
    return {
      ...node,
      children: node.children.map((child) =>
        updateTreeNode(child, nodeName, updates)
      ),
    };
  }

  return node;
};

// Helper: get parent path
const findParentPath = (tree, target, path = []) => {
  if (!tree || !target) return null;
  if (tree.name === target) return path;
  if (tree.children) {
    for (let child of tree.children) {
      let result = findParentPath(child, target, [...path, tree.name]);
      if (result) return result;
    }
  }
  return null;
};

const hasChildren = (nodeName, data) => {
  const findNode = (node) => {
    if (!node) return false;
    if (node.name === nodeName) {
      return node.children && node.children.length > 0;
    }
    if (node.children) {
      for (let child of node.children) {
        if (findNode(child)) return true;
      }
    }
    return false;
  };
  return findNode(data);
};

const metricsData = {
  quality_average: "Quality",
  gramatical_accuracy_average: "Grammatical Accuracy",
  coverage_average: "Coverage",
};

// Semantic color function: green (high) → yellow (medium) → red (low)
const getSemanticColor = (node) => {
  const val = node.value;
  if (val >= 80) return "#4caf50"; // green — high quality
  if (val >= 60) return "#8bc34a"; // light green
  if (val >= 40) return "#ffc107"; // amber — medium
  if (val >= 20) return "#ff9800"; // orange — below average
  return "#f44336"; // red — low quality
};

const TreeMap = ({ selectedMetric, treeMapQuestionSet }) => {
  const [defaultData, setDefaultData] = useState([]);
  const [pathValues, setPathValues] = useState(["Quality"]);
  const [commentInput, setCommentInput] = useState({});
  const [activeCommentNode, setActiveCommentNode] = useState(null);
  const wantsToComment = {};
  const [openThumbsDownModel, setOpenThumbsDownModel] = useState(false);
  const [pendingDislikeNode, setPendingDislikeNode] = useState(null);
  const feedbackCommentRef = useRef(null);
  const dispatch = useDispatch();

  const transformNode = (node) => {
    let value;
    if (selectedMetric === "quality_average") {
      value = node?.quality_average;
    } else if (selectedMetric === "gramatical_accuracy_average") {
      value = node?.gramatical_accuracy_average;
    } else if (selectedMetric === "coverage_average") {
      value = node?.coverage_average;
    } else {
      value = "";
    }
    return {
      name: node?.topic_name,
      value,
      children: (node?.children || []).map(transformNode),
    };
  };
  const treeMapData = useSelector((state) => state?.treeMap?.data);

  const [treeData, setTreeData] = useState(null);

  const fetchMapData = async () => {
    const payload = [treeMapQuestionSet];
    const res = await dispatch(fetchTreeMapData(payload));
    setPathValues([res.payload?.topic_name]);
  };

  useEffect(() => {
    fetchMapData();
  }, [treeMapQuestionSet]);

  useEffect(() => {
    if (treeMapData) {
      const initialTreeData = transformNode(treeMapData);
      setTreeData(initialTreeData);
      setDefaultData({
        name: initialTreeData.name,
        value: initialTreeData.value,
        children: initialTreeData.children?.map((ele) => ({
          name: ele?.name,
          value: ele?.value,
          comment: ele?.comment,
        })),
      });
    }
  }, [treeMapData, selectedMetric]);

  useEffect(() => {
    if (treeMapData) {
      const initialTreeData = transformNode(treeMapData);
      const selectedObj = findNodeByName(initialTreeData, defaultData.name);

      setDefaultData({
        name: selectedObj?.name,
        value: selectedObj?.value,
        children: selectedObj?.children?.map((ele) => ({
          name: ele?.name,
          value: ele?.value,
          comment: ele?.comment,
        })),
      });
    }
  }, [selectedMetric]);

  const findChild = (node, targetName) => {
    if (node?.name === targetName) {
      const children =
        node?.children?.map(({ name, value, comment, liked, disliked }) => ({
          name,
          value,
          comment,
          liked,
          disliked,
        })) || [];
      setDefaultData({ name: targetName, children });
    } else if (node?.children) {
      node.children.forEach((child) => findChild(child, targetName));
    }
  };

  const refreshCurrentView = (data) => {
    const currentNode = pathValues[pathValues.length - 1];
    findChild(data, currentNode);
  };

  const handleInteraction = (nodeName, type, event, comment) => {
    event.stopPropagation();
    event.preventDefault();

    const node = findNodeByName(treeData, nodeName);
    if (!node) return;

    if (type === "like") {
      const updated = {
        liked: !node?.liked,
        disliked: false,
        comment: "",
      };

      const newData = updateTreeNode(treeData, nodeName, updated);
      setTreeData(newData);
      refreshCurrentView(newData);

      const payload = {
        topic_name: nodeName,
        feedback: 1,
        comments: "",
      };
      dispatch(feedbackTreeMapData(payload));
    } else if (type === "dislike") {
      if (node.disliked) {
        const updated = {
          liked: false,
          disliked: false,
          comment: "",
        };

        const newData = updateTreeNode(treeData, nodeName, updated);
        setTreeData(newData);
        refreshCurrentView(newData);
        return;
      }

      setPendingDislikeNode(nodeName);
      setOpenThumbsDownModel(true);
    }
  };
  const handleCommentChange = (nodeName, value) => {
    setCommentInput((prev) => ({
      ...prev,
      [nodeName]: value,
    }));
  };

  const handleThumbsToggle = (type, comment) => {
    if (!pendingDislikeNode) return;

    const node = findNodeByName(treeData, pendingDislikeNode);
    if (!node) return;

    const updated = {
      liked: false,
      disliked: true,
      comment: comment || "",
    };

    const newData = updateTreeNode(treeData, pendingDislikeNode, updated);
    setTreeData(newData);
    refreshCurrentView(newData);

    // Cleanup
    setOpenThumbsDownModel(false);
    setPendingDislikeNode(null);
  };

  const handleCommentSubmit = (nodeName) => {
    if (commentInput[nodeName]) {
      const newData = updateTreeNode(treeData, nodeName, {
        comment: commentInput[nodeName],
      });
      setTreeData(newData);
      setCommentInput((prev) => ({ ...prev, [nodeName]: "" }));
      setActiveCommentNode(null);
      refreshCurrentView(newData);
    }
  };

  const findParent = (name) => {
    const parentData = findParentPath(treeData, name);
    const fullPath = [...parentData, name];
    setPathValues(fullPath);
    findChild(treeData, fullPath[fullPath.length - 1]);
  };

  const handleNodeClick = (node, event) => {
    const checkChild = hasChildren(node.data.name, treeData);
    if (checkChild) {
      const newPath = findParentPath(treeData, node.data.name);
      const newPathWithCurrent = [...newPath, node.data.name];
      setPathValues(newPathWithCurrent);
      findChild(treeData, node.data.name);
    }
  };

  useEffect(() => {
    if (defaultData.length === 0) {
      setDefaultData({
        name: treeData?.name,
        children: treeData?.children?.map(({ name, value, comment }) => ({
          name,
          value,
          comment,
        })),
      });
    }
  }, [treeData]);

  const customLabel = (node) => {
    const interaction = node.data || {};
    return (
      <tspan>
        <tspan x="0" dy="-1.5em" fontWeight="bold" fontSize="16px" fill="black">
          {node.data.name}
        </tspan>
        <tspan x="0" dy="1.5em" fontSize="16px" fill="black">
          {metricsData[selectedMetric]}: {node.data.value}
        </tspan>
        {interaction.comment && (
          <tspan x="0" dy="1.5em" fontSize="16px" fill="black">
            Comment: {interaction.comment}
          </tspan>
        )}
        <tspan x="-1.3" dy="2em" fontSize="16px" fill="black">
          <tspan
            onMouseDown={(e) =>
              handleInteraction(node.data.name, "like", e, interaction.comment)
            }
            x="-20"
            style={{
              cursor: "pointer",
              fill: interaction.liked ? "#4caf50" : "#999",
              pointerEvents: "auto",
              fontSize: "22px",
            }}
          >
            {interaction.liked ? "\u25B2" : "\u25B3"}
          </tspan>
          <tspan
            x="20"
            onMouseDown={(e) =>
              handleInteraction(
                node.data.name,
                "dislike",
                e,
                interaction.comment
              )
            }
            style={{
              cursor: "pointer",
              fill: interaction.disliked ? "#f44336" : "#999",
              pointerEvents: "auto",
              marginLeft: "30px",
              fontSize: "22px",
            }}
          >
            {interaction.disliked ? "\u25BC" : "\u25BD"}
          </tspan>
        </tspan>
        {interaction.disliked && wantsToComment[node.data.name] && (
          <foreignObject x="0" y="60" width="120" height="40">
            <TextField
              size="small"
              placeholder="Add comment"
              value={commentInput[node.data.name] || ""}
              onChange={(e) =>
                handleCommentChange(node.data.name, e.target.value)
              }
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  handleCommentSubmit(node.data.name);
                }
              }}
              variant="outlined"
              fullWidth
              style={{ fontSize: "12px" }}
            />
          </foreignObject>
        )}
      </tspan>
    );
  };

  return (
    <Box>
      <Box style={{ marginBottom: "90px" }}>
        <Box
          style={{
            display: "flex",
            alignItems: "center",
            gap: "10px",
            fontSize: "16px",
            fontWeight: "bold",
            color: "#333",
            background: "#f8f9fa",
            padding: "10px 15px",
            borderRadius: "5px",
            boxShadow: "0px 2px 4px rgba(0, 0, 0, 0.1)",
          }}
        >
          {pathValues.map((name, i) => (
            <Box key={name} style={{ display: "flex", alignItems: "center" }}>
              <button
                type="button"
                onClick={() => findParent(name)}
                style={{
                  background: "none",
                  border: "none",
                  padding: 0,
                  font: "inherit",
                  cursor: "pointer",
                  color: i === pathValues.length - 1 ? "#000" : "#1976d2",
                  fontWeight: i === pathValues.length - 1 ? "bold" : "normal",
                }}
              >
                {name}
              </button>
              {i < pathValues.length - 1 && (
                <span style={{ marginLeft: "8px", color: "#888" }}>/</span>
              )}
            </Box>
          ))}
        </Box>

        <Box
          style={{
            display: "flex",
            height: 500,
            gap: "20px",
            marginTop: "15px",
          }}
        >
          <Box
            style={{
              width: "100%",
              background: "#f5f5f5",
              padding: "10px",
              borderRadius: "8px",
            }}
          >
            <ResponsiveTreeMap
              data={defaultData}
              identity="name"
              value="value"
              label={customLabel}
              labelSkipSize={0}
              labelTextColor={{ from: "color", modifiers: [["darker", 2]] }}
              colors={getSemanticColor}
              borderWidth={2}
              borderColor={{ from: "color", modifiers: [["darker", 0.3]] }}
              parentLabelPosition="top"
              enableParentLabel
              tile="binary"
              onClick={handleNodeClick}
            />
          </Box>
        </Box>

        {activeCommentNode && (
          <Box
            mt={2}
            p={2}
            style={{
              background: "#fff",
              border: "1px solid #ccc",
              borderRadius: 4,
            }}
          >
            <TextField
              fullWidth
              label={"Enter comment"}
              placeholder={`Add comment for "${activeCommentNode}"`}
              value={commentInput[activeCommentNode] || ""}
              onChange={(e) =>
                handleCommentChange(activeCommentNode, e.target.value)
              }
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  handleCommentSubmit(activeCommentNode);
                }
              }}
              autoFocus
              variant="outlined"
              size="small"
            />
          </Box>
        )}
      </Box>

      <CommonModel
        title="Provide Feedback"
        open={openThumbsDownModel}
        handleClose={() => setOpenThumbsDownModel(false)}
        handleSave={() => {
          const comment = feedbackCommentRef.current?.value || "";
          handleThumbsToggle("isThumbsDown", comment);
          const payload = {
            topic_name: pendingDislikeNode,
            feedback: -1,
            comments: comment,
          };

          dispatch(feedbackTreeMapData(payload));
        }}
        content={
          <Box className="w-sm">
            <TextField
              inputRef={feedbackCommentRef}
              placeholder="Enter comment (optional)"
              multiline
              rows={4}
              fullWidth
            />
          </Box>
        }
      />
    </Box>
  );
};

export default TreeMap;

TreeMap.propTypes = {
  selectedMetric: PropTypes.any,
  treeMapQuestionSet: PropTypes.any,
};
