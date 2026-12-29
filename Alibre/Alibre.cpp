#include <windows.h>
#include <iostream>
#include <string>
#include <vector>
#include <oaidl.h>
#include <unordered_map>
#include <algorithm>
#include "json.hpp"
#include <unordered_set>
#include <fstream>
#include <thread>
//#include <cmath>

// #define TEST
// #define BUILD_AS_DLL

#define JSON_DUMP
#define JSON_NL " "

using json = nlohmann::ordered_json;

#if defined(__CLION_IDE__) || defined(__clang__)
// Editor / clangd / clang-tidy only

#if !defined(RELEASE_DLL)
#include "x64\Debug\AlibreX.tlh"
#else
#include "x64\Debug\AlibreX.tlh"
#endif

// Point this path to your Alibre Design installation folder
#else
#import "C:\\Program Files\\Alibre Design 29.1.1.29133\\Program\\AlibreX.tlb" \
 no_namespace named_guids rename("SendMessage", "AlibreSendMessage")
#endif

// #include <unordered_set>

// json entities = json::array();

enum class DatumMode
{
 BottomLeft,
 TopLeft,
 BottomRight,
 TopRight,
 Center,
 WorldOrigin
};

using clk = std::chrono::steady_clock;
auto ms = [](auto a, auto b)
{
 return std::chrono::duration<double, std::milli>(b - a).count();
};

#include <regex>

std::string PrettyPrintCompactCoords(const json& j)
{
 std::string raw = j.dump(2);
 static const std::regex shortNumArray(
  R"(\[\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?){1,3})\s*\])"
  );
 std::string compact = std::regex_replace(raw, shortNumArray, "[$1]");

 // Replace newlines + indentation inside those collapsed [...] arrays with a single space
 static const std::regex newlineInArray(R"(,\r?\n\s+(?=-?\d))");
 return std::regex_replace(compact, newlineInArray, ", ");
}

namespace
{
 std::string FormatInlineJson(const json& val)
 {
  if (val.is_object())
  {
   if (val.empty()) return "{}";
   std::string out = "{";
   bool first = true;
   for (const auto& [k, v] : val.items())
   {
    if (!first) out += ", ";
    first = false;
    out += json(k).dump() + ": " + FormatInlineJson(v);
   }
   out.append("}");
   return out;
  }
  if (val.is_array())
  {
   if (val.empty()) return "[]";
   std::string out = "[";
   for (size_t i = 0; i < val.size(); ++i)
   {
    if (i > 0) out += ", ";
    out += FormatInlineJson(val[i]);
   }
   out.append("]");
   return out;
  }
  return val.dump();
 }

 // Appends `closer` (e.g. " }", " ],") to the last line of `block` if it fits under maxLen
 std::string AttachClosing(const std::string& block, const std::string& closer, size_t maxLen, const std::string& fallbackPad)
 {
  size_t lastNl = block.rfind('\n');
  size_t lastLineLen = (lastNl == std::string::npos) ? block.size() : (block.size() - lastNl - 1);
  if (lastLineLen + closer.size() <= maxLen)
  {
   return block + closer;
  }
  size_t trim = 0;
  while (trim < closer.size() && closer[trim] == ' ') ++trim;
  return block + "\n" + fallbackPad + closer.substr(trim);
 }

 std::string FormatArrayElements(const json& arr, size_t maxLen, int indent, int level);
}

std::string PrettyPrintJsonPacked(
 const json& data,
 size_t maxLen = 100,
 int indent = 2,
 int level = 0,
 bool indentOpening = true)
{
 std::string pad(indent * level, ' ');
 std::string childPad(indent * (level + 1), ' ');
 std::string openPad = indentOpening ? pad : "";

 if (data.is_object())
 {
  if (data.empty()) return openPad + "{}";

  std::vector<std::string> lines;
  std::string firstLineOpen = openPad + "{ ";
  std::string currentLine;
  bool isFirstLine = true;

  auto flushCurrentLine = [&](bool addTrailingComma)
   {
    if (!currentLine.empty())
    {
     const std::string& prefix = isFirstLine ? firstLineOpen : childPad;
     lines.push_back(prefix + currentLine + (addTrailingComma ? "," : ""));
     currentLine.clear();
     isFirstLine = false;
    }
   };

  size_t idx = 0;
  size_t total = data.size();
  for (const auto& [k, v] : data.items())
  {
   bool isLast = (idx + 1 == total);
   size_t extraComma = isLast ? 0 : 1;
   std::string keyPrefix = json(k).dump() + ": ";
   const std::string& activePad = isFirstLine ? firstLineOpen : childPad;

   if (v.is_array())
   {
    std::string inlineArr = keyPrefix + FormatInlineJson(v);
    if (v.empty() || activePad.size() + inlineArr.size() + extraComma < maxLen)
    {
     if (currentLine.empty())
      currentLine = inlineArr;
     else if (activePad.size() + currentLine.size() + 2 + inlineArr.size() + extraComma < maxLen)
      currentLine += ", " + inlineArr;
     else
     {
      flushCurrentLine(true);
      currentLine = inlineArr;
     }
    }
    else
    {
     flushCurrentLine(true);
     if (isFirstLine)
     {
      lines.push_back(openPad + "{");
      isFirstLine = false;
     }
     std::string arrHeader = childPad + keyPrefix + "[";
     std::string arrBody = FormatArrayElements(v, maxLen, indent, level + 2);
     std::string combined = arrHeader.append("\n") + arrBody;
     lines.push_back(AttachClosing(combined, isLast ? " ]" : " ],", maxLen, childPad));
    }
   }
   else if (v.is_object())
   {
    std::string inlineObj = keyPrefix + FormatInlineJson(v);
    if (currentLine.empty() && activePad.size() + inlineObj.size() + extraComma < maxLen)
    {
     currentLine = inlineObj;
    }
    else if (!currentLine.empty() && activePad.size() + currentLine.size() + 2 + inlineObj.size() + extraComma < maxLen)
    {
     currentLine += ", " + inlineObj;
    }
    else
    {
     flushCurrentLine(true);
     const std::string& nextPad = isFirstLine ? firstLineOpen : childPad;
     if (nextPad.size() + inlineObj.size() + extraComma < maxLen)
     {
      currentLine = inlineObj;
     }
     else
     {
      if (isFirstLine)
      {
       lines.push_back(openPad + "{");
       isFirstLine = false;
      }
      std::string nested = PrettyPrintJsonPacked(v, maxLen, indent, level + 1, false);
      lines.push_back(childPad + keyPrefix.append(nested) + (isLast ? "" : ","));
     }
    }
   }
   else
   {
    std::string entry = keyPrefix + FormatInlineJson(v);
    if (currentLine.empty())
     currentLine = entry;
    else if (activePad.size() + currentLine.size() + 2 + entry.size() + extraComma < maxLen)
     currentLine += ", " + entry;
    else
    {
     flushCurrentLine(true);
     currentLine = entry;
    }
   }
   ++idx;
  }

  flushCurrentLine(false);
  if (isFirstLine)
   lines.push_back(openPad + "{}");
  else
   lines.back() = AttachClosing(lines.back(), " }", maxLen, pad);

  std::string result;
  for (size_t i = 0; i < lines.size(); ++i)
  {
   if (i > 0) result += '\n';
   result += lines[i];
  }
  return result;
 }

 if (data.is_array())
 {
  if (data.empty()) return openPad + "[]";
  std::string combined = openPad + "[\n" + FormatArrayElements(data, maxLen, indent, level + 1);
  return AttachClosing(combined, " ]", maxLen, pad);
 }

 return openPad + FormatInlineJson(data);
}

namespace
{
 std::string FormatArrayElements(const json& arr, size_t maxLen, int indent, int level)
 {
  std::string elemPad(indent * level, ' ');
  std::vector<std::string> lines;
  std::string currentLine;

  auto flushLine = [&](bool addTrailingComma)
   {
    if (!currentLine.empty())
    {
     lines.push_back(elemPad + currentLine + (addTrailingComma ? "," : ""));
     currentLine.clear();
    }
   };

  for (size_t i = 0; i < arr.size(); ++i)
  {
   bool isLast = (i + 1 == arr.size());
   size_t extraComma = isLast ? 0 : 1;
   std::string inlineItem = FormatInlineJson(arr[i]);

   if (elemPad.size() + inlineItem.size() + extraComma < maxLen)
   {
    if (currentLine.empty())
     currentLine = inlineItem;
    else if (elemPad.size() + currentLine.size() + 2 + inlineItem.size() + extraComma < maxLen)
     currentLine += ", " + inlineItem;
    else
    {
     flushLine(true);
     currentLine = inlineItem;
    }
   }
   else
   {
    flushLine(true);
    std::string formattedComplex = PrettyPrintJsonPacked(arr[i], maxLen, indent, level, true);
    if (!isLast)
     formattedComplex = AttachClosing(formattedComplex, ",", maxLen, elemPad);
    lines.push_back(formattedComplex);
   }
  }

  flushLine(false);

  std::string result;
  for (size_t i = 0; i < lines.size(); ++i)
  {
   if (i > 0) result += '\n';
   result += lines[i];
  }
  return result;
 }
}

double RoundMm10(double v)
{
 return std::round(v * 100000.0) / 10000.0;
}

double RoundMm(double v)
{
 return std::round(v * 10000.0) / 10000.0;
}

struct Vec3
{
 double x = 0.0, y = 0.0, z = 0.0;

 Vec3 operator-(const Vec3& b) const
  {
   return { x - b.x, y - b.y, z - b.z };
  }

 [[nodiscard]] double Dot(const Vec3& b) const
  {
   return x * b.x + y * b.y + z * b.z;
  }

 [[nodiscard]] Vec3 Cross(const Vec3& b) const
  {
   return{
    y * b.z - z * b.y,
    z * b.x - x * b.z,
    x * b.y - y * b.x
   };
  }

 [[nodiscard]] Vec3 Normalized() const
  {
   double len = std::sqrt(x * x + y * y + z * z);
   return (len > 1e-12) ? Vec3{ x / len, y / len, z / len } : Vec3{ 0.0, 0.0, 0.0 };
  }

 [[nodiscard]] json ToJson() const
  {
   return json::array({ x, y, z });
  }
};

inline void toJson(json& j, const Vec3& v)
{
 j = json::array({ v.x, v.y, v.z });
}

struct Pt2D
{
 double x = 0.0;
 double y = 0.0;
};

void printVec(const char *label, Vec3 v)
{
 printf("%10s (%7.2f %7.2f %7.2f\n", label, v.x, v.y, v.z);
}

struct PlaneProjector2D
{
 bool valid = false;
 Vec3 origin_cm;
 Vec3 u_axis;
 Vec3 v_axis;
 Vec3 normal;
 double offset_u_mm = 0.0;
 double offset_v_mm = 0.0;

 // Initializes the 2D coordinate frame and datum offset from a planar IADFace
 bool InitFromFace(const IADFacePtr& face, DatumMode mode = DatumMode::BottomLeft)
  {
   valid = false;
   if (face == nullptr)
    return false;

   // QueryInterface for planar surface
   IADPlanePtr plane = face->Geometry;
   if (plane == nullptr)
    return false;

   IADPointPtr origPt = plane->RootPoint;
   IADVectorPtr normVec = plane->Normal;

   origin_cm = { origPt->X, origPt->Y, origPt->Z };
   normal = Vec3{ normVec->X, normVec->Y, normVec->Z }.Normalized();

   // Choose a stable horizontal reference axis perpendicular to normal
   Vec3 refAxis = (std::fabs(normal.z) > 0.9) ? Vec3{ 1.0, 0.0, 0.0 } : Vec3{ 0.0, 0.0, 1.0 };
   if (std::fabs(normal.Dot(refAxis)) > 0.9)
   {
    refAxis = { 1.0, 0.0, 0.0 };
   }

   // Right-handed 2D basis: u_axis = ref x normal (or normal x ref), v_axis = normal x u_axis
   v_axis = normal.Cross(refAxis).Normalized();
   u_axis = v_axis.Cross(normal).Normalized();

   // Compute 2D bounding box across all vertices (and full circle extents) in mm
   double min_u = 1e18, max_u = -1e18;
   double min_v = 1e18, max_v = -1e18;

   auto expandBounds = [&](double u, double v)
    {
     min_u = (std::min)(min_u, u);
     max_u = (std::max)(max_u, u);
     min_v = (std::min)(min_v, v);
     max_v = (std::max)(max_v, v);
    };

   IADLoopsPtr loops = face->Loops;
   for (long l = 0; l < loops->Count; ++l)
   {
    IADLoopPtr loop = loops->GetItem(l);
    IADEdgesPtr edges = loop->Edges;
    for (long e = 0; e < edges->Count; ++e)
    {
     IADEdgePtr edge = edges->GetItem(e);
     IADCurvePtr curve = edge->Geometry;

     if (curve->CurveType == ADGeometryType_AD_CIRCLE)
     {
      IADCirclePtr circ = curve;
      Pt2D c = ProjectRawMm(circ->Center);
      double r_mm = RoundMm10(circ->Radius);
      expandBounds(c.x - r_mm, c.y - r_mm);
      expandBounds(c.x + r_mm, c.y + r_mm);
     }
     else
     {
      if (edge->StartVertex != nullptr)
      {
       Pt2D p1 = ProjectRawMm(edge->StartVertex->Point);
       expandBounds(p1.x, p1.y);
      }
      if (edge->EndVertex != nullptr)
      {
       Pt2D p2 = ProjectRawMm(edge->EndVertex->Point);
       expandBounds(p2.x, p2.y);
      }
     }
    }
   }

   if (min_u > max_u)
    return false;

   switch (mode)
   {
   case  DatumMode::BottomLeft:
    offset_u_mm = min_u;
    offset_v_mm = min_v;
    break;

   case  DatumMode::Center:
    offset_u_mm = 0.5 * (min_u + max_u);
    offset_v_mm = 0.5 * (min_v + max_v);
    break;


   case  DatumMode::TopLeft:
    offset_u_mm = min_u;
    offset_v_mm = max_v;
    break;

   case  DatumMode::BottomRight:
    offset_u_mm = max_u;
    offset_v_mm = min_v;
    break;

   case  DatumMode::TopRight:
    offset_u_mm = max_u;
    offset_v_mm = max_v;
    break;

   case  DatumMode::WorldOrigin:
    Vec3 worldZero = { 0.0, 0.0, 0.0 };
    Vec3 delta = worldZero - origin_cm;
    offset_u_mm = RoundMm10(delta.Dot(u_axis));
    offset_v_mm = RoundMm10(delta.Dot(v_axis));
    break;
   }
   valid = true;

   printVec("origin_cm ", origin_cm);
   printVec("u_axis    ", u_axis);
   printVec("v_axis    ", v_axis);
   printVec("normal    ", normal);
   printf("offset (%7.2f, %7.2f)\n", offset_u_mm, offset_v_mm);

   return valid;
  }

 // Projects a 3D point (cm) to raw plane coordinates (mm) before datum shift
 [[nodiscard]] Pt2D ProjectRawMm(const IADPointPtr& pt) const
  {
   Vec3 p = { pt->X, pt->Y, pt->Z };
   Vec3 d = p - origin_cm;
   return { d.Dot(u_axis) * 10.0, d.Dot(v_axis) * 10.0 };
  }

 // Projects a 3D point (cm) to final 2D workpiece coordinates (mm)
 [[nodiscard]] Pt2D To2D(const IADPointPtr& pt) const
  {
   Pt2D raw = ProjectRawMm(pt);
   return { raw.x - offset_u_mm, raw.y - offset_v_mm };
  }

 // Determines if an arc sweeps CCW (+1) or CW (-1) in the 2D plane
 [[nodiscard]] bool IsArcCCW(const IADCircularArcPtr& arc, bool isSenseReversed) const
  {
   IADVectorPtr ax = arc->Axis;
   Vec3 arcAxis = { ax->X, ax->Y, ax->Z };
   bool sameDir = (arcAxis.Dot(normal) > 0.0);
   return isSenseReversed ? !sameDir : sameDir;
  }
};

//PlaneProjector2D plane2D;

#include <cstdint>
#include <stdexcept>
// #include <string>
#include <string_view>
// #include <unordered_map>

uint64_t HashKey64(std::string_view text)
{
 uint64_t h = 14695981039346656037ULL; // FNV-1a 64-bit offset basis
 for (unsigned char c : text)
 {
  h ^= c;
  h *= 1099511628211ULL;            // FNV-1a 64-bit prime
 }
 return h;
}

uint64_t InternKey(
 std::string_view entityType, // "face", "edge", or "vertex"
 std::string_view rawKey,
 std::unordered_map<uint64_t, std::string>& rawById)
{
 if (rawKey.empty())
  throw std::runtime_error(std::string("Empty ") + std::string(entityType) + " key");

 std::string tagged;
 tagged.reserve(entityType.size() + 1 + rawKey.size());
 tagged.append(entityType);
 tagged.push_back(':');
 tagged.append(rawKey);

 uint64_t id = HashKey64(tagged);
 auto it = rawById.find(id);
 if (it != rawById.end())
 {
  if (it->second != tagged)
  {
   throw std::runtime_error(
    "Key hash collision on " + std::string(entityType) +
    ": '" + tagged + "' vs '" + it->second + "'");
  }
  return id;
 }

 rawById[id] = std::move(tagged);
 return id;
}

struct LoopInfo
{
 bool isOuter = false;
 std::vector<unsigned int> edgeIds;
};

struct FaceInfo
{
 unsigned int id = 0;
 std::string label;
 bool isPlane = false;
 Vec3 normal = { 0.0, 0.0, 0.0 };
 Vec3 rootPointCm = { 0.0, 0.0, 0.0 };
 // double depthMm = 0.0;          // CalcDepthMm(plane->RootPoint, topOriginCm, topNormal)
 // double minDepthMm = 0.0;       // filled once from vertices/edges
 // double maxDepthMm = 0.0;
 std::vector<LoopInfo> loops;
 std::vector<unsigned int> edgeIds;
};

struct VertexInfo
{
 uint64_t id = 0;
 std::string label;
 Vec3 posCm = { 0.0, 0.0, 0.0 };
};

struct EdgeInfo
{
 uint64_t id = 0;
 std::string label;
 uint64_t startVertId = 0;          // 0 when missing (e.g. vertexless circle seam)
 uint64_t endVertId = 0;
 bool isSenseReversed = false;
 std::vector<uint64_t> faceIds;     // replaces edgeToFaces if you prefer one lookup
};

struct Snapshot
{
 std::unordered_map<uint64_t, FaceInfo> faces;
 std::unordered_map<uint64_t, EdgeInfo> edges;
 std::unordered_map<uint64_t, VertexInfo> vertices;
};

// #include <comutil.h>
//
// std::string BstrToUtf8(const BSTR bstr)
// {
//  if (bstr == nullptr)
//   return {};
//
//  const UINT wlen = SysStringLen(bstr);
//  if (wlen == 0)
//   return {};
//
//  const int byteCount = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS,
// 					   bstr, static_cast<int>(wlen),
// 					   nullptr, 0, nullptr, nullptr);
//  if (byteCount <= 0)
//   throw std::runtime_error("Invalid UTF-16 in CAD entity key");
//
//  std::string out;
//  const int written = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, bstr, static_cast<int>(wlen),
// 					 out.data(), byteCount, nullptr, nullptr);
//  if (written != byteCount)
//   throw std::runtime_error("Failed to convert CAD entity key to UTF-8");
//
//  return out;
// }
//
// std::string BstrToUtf8(_bstr_t& bstr)
// {
//  return BstrToUtf8(bstr.GetBSTR());
// }

std::string SafeArrayKeyToBytes(SAFEARRAY* psa)
{
 if (psa == nullptr)
  return {};

 if (SafeArrayGetDim(psa) != 1)
 {
  SafeArrayDestroy(psa);
  throw std::runtime_error("Expected 1D SAFEARRAY for CAD entity key");
 }

 LONG lbound = 0;
 LONG ubound = -1;
 if (FAILED(SafeArrayGetLBound(psa, 1, &lbound)) ||
     FAILED(SafeArrayGetUBound(psa, 1, &ubound)))
 {
  SafeArrayDestroy(psa);
  throw std::runtime_error("Failed to read SAFEARRAY bounds");
 }

 const UINT elemSize = SafeArrayGetElemsize(psa);
 const LONG count = (ubound >= lbound) ? (ubound - lbound + 1) : 0;
 const size_t totalBytes = static_cast<size_t>(count) * elemSize;

 std::string out;
 if (totalBytes > 0)
 {
  void* data = nullptr;
  if (FAILED(SafeArrayAccessData(psa, &data)))
  {
   SafeArrayDestroy(psa);
   throw std::runtime_error("Failed to lock SAFEARRAY key");
  }
  out.resize(totalBytes);
  std::memcpy(out.data(), data, totalBytes);
  SafeArrayUnaccessData(psa);
 }

 SafeArrayDestroy(psa);
 return out;
}

Snapshot BuildSnapshot(const IADFacesPtr& faces, const IADEdgesPtr& edges, const IADVerticesPtr& verts)
{
    Snapshot snap;
    char buf[32];

    std::unordered_map<uint64_t, std::string> faceRawById;
    std::unordered_map<uint64_t, std::string> edgeRawById;
    std::unordered_map<uint64_t, std::string> vertRawById;

    const long vCount = verts->Count;
    const long eCount = edges->Count;
    const long fCount = faces->Count;

    snap.vertices.reserve(static_cast<size_t>(vCount));
    snap.edges.reserve(static_cast<size_t>(eCount));
    snap.faces.reserve(static_cast<size_t>(fCount));

    // 1. Vertices ("Vertex<1>" .. "Vertex<N>")
    auto t0 = clk::now();
    for (long i = 0; i < vCount; ++i)
    {
        IADVertexPtr v = verts->GetItem(i);
        uint64_t vid = InternKey("vertex", SafeArrayKeyToBytes(v->Key), vertRawById);
        sprintf_s(buf, "Vertex<%ld>", i + 1);

        IADPointPtr p = v->Point;
        VertexInfo& vinfo = snap.vertices[vid];
        vinfo.id = vid;
        vinfo.label = buf;
        vinfo.posCm = { p->X, p->Y, p->Z };
    }
    printf("*** vertex cache %.0f\n", ms(t0, clk::now()));

    // 2. Edges ("Edge<1>" .. "Edge<N>")
    auto t1 = clk::now();
    for (long i = 0; i < eCount; ++i)
    {
        IADEdgePtr e = edges->GetItem(i);
        uint64_t eid = InternKey("edge", SafeArrayKeyToBytes(e->Key), edgeRawById);
        sprintf_s(buf, "Edge<%ld>", i + 1);

        EdgeInfo& einfo = snap.edges[eid];
        einfo.id = eid;
        einfo.label = buf;
        einfo.isSenseReversed = (e->IsSenseReversed == VARIANT_TRUE);

        if (IADVertexPtr sv = e->StartVertex)
            einfo.startVertId = InternKey("vertex", SafeArrayKeyToBytes(sv->Key), vertRawById);
        if (IADVertexPtr ev = e->EndVertex)
            einfo.endVertId = InternKey("vertex", SafeArrayKeyToBytes(ev->Key), vertRawById);
    }
    printf("*** edge cache %.0f\n", ms(t1, clk::now()));

    // 3. Faces ("Face<1>" .. "Face<N>") + loop/adjacency links
    auto t2 = clk::now();
    for (long i = 0; i < fCount; ++i)
    {
        IADFacePtr f = faces->GetItem(i);
        uint64_t fid = InternKey("face", SafeArrayKeyToBytes(f->Key), faceRawById);
        sprintf_s(buf, "Face<%ld>", i + 1);

        FaceInfo& finfo = snap.faces[fid];
        finfo.id = fid;
        finfo.label = buf;

        if (IADPlanePtr pln = f->Geometry)
        {
            IADVectorPtr n = pln->Normal;
            IADPointPtr rp = pln->RootPoint;
            finfo.isPlane = true;
            finfo.normal = { n->X, n->Y, n->Z };
            finfo.rootPointCm = { rp->X, rp->Y, rp->Z };
        }

        IADLoopsPtr fLoops = f->Loops;
        const long loopCount = fLoops->Count;
        for (long li = 0; li < loopCount; ++li)
        {
            IADLoopPtr lp = fLoops->GetItem(li);
            LoopInfo linfo;
            linfo.isOuter = (lp->IsOuter == VARIANT_TRUE);

            IADEdgesPtr lEdges = lp->Edges;
            const long edgeCount = lEdges->Count;
            for (long ei = 0; ei < edgeCount; ++ei)
            {
                IADEdgePtr ed = lEdges->GetItem(ei);
                uint64_t eid = InternKey("edge", SafeArrayKeyToBytes(ed->Key), edgeRawById);

                linfo.edgeIds.push_back(eid);
                finfo.edgeIds.push_back(eid);

                auto eit = snap.edges.find(eid);
                if (eit != snap.edges.end())
                {
                    auto& fids = eit->second.faceIds;
                    if (std::find(fids.begin(), fids.end(), fid) == fids.end())
                        fids.push_back(fid);
                }
            }
            finfo.loops.push_back(std::move(linfo));
        }
    }
    printf("*** face cache %.0f\n", ms(t2, clk::now()));

    return snap;
}

unsigned int KeyToShortId(SAFEARRAY *psa);

struct PartLabelCache
{
 std::string cachedSessionId;
 std::string partName;
 long lastFaceCount = -1;
 long lastEdgeCount = -1;
 long lastVertCount = -1;

 std::unordered_map<unsigned int, std::string> labels;

 // Scans all Faces, Edges, and Vertices upfront when a part opens or its topology count changes
 bool UpdateIfNeeded(const IADSessionPtr& session)
  {
   if (session == nullptr)
    return false;

   // 1. Read unique session identifier (falls back to Name if needed)
   std::string currentSessionId;
   try
   {
    _bstr_t idBstr = session->Identifier;
    currentSessionId = (idBstr.length() > 0)
     ? std::string((const char*)idBstr)
     : std::string((const char*)session->Name);
   }
   catch (const _com_error&)
   {
    currentSessionId = (const char*)session->Name;
   }

   // 2. Get B-Rep topology counts from the session's active body/part
   IADPartSessionPtr partSession = session;
   if (partSession == nullptr || partSession->Bodies->Count == 0)
    return false;

   std::string currentName = (const char*)session->Name;
   IADPartSessionPtr part = session;
   if (part == nullptr || part->Bodies->Count == 0)
   {
    labels.clear();
    partName = currentName;
    lastFaceCount = lastEdgeCount = lastVertCount = -1;
    return false;
   }

   auto body = part->Bodies->GetItem(0);
   auto faces = body->Faces;
   auto edges = body->Edges;
   auto verts = body->Vertices;

   long fCount = faces->Count;
   long eCount = edges->Count;
   long vCount = verts->Count;

   // Skip full rescan if part and topology counts haven't changed
   if (cachedSessionId == currentSessionId &&
       currentName == partName &&
       fCount == lastFaceCount &&
       eCount == lastEdgeCount &&
       vCount == lastVertCount)
   {
    return false;
   }

   cachedSessionId = currentSessionId;
   partName = currentName;
   lastFaceCount = fCount;
   lastEdgeCount = eCount;
   lastVertCount = vCount;

   labels.clear();
   labels.reserve((fCount + eCount + vCount));

   // BuildSnapshot(faces,edges,verts);

   char buf[32];
   auto t0 = clk::now();
   // 1. Index all Faces ("Face<1>" .. "Face<N>")
   for (long i = 0; i < fCount; ++i)
   {
    IADFacePtr f = faces->GetItem(i);
    sprintf_s(buf, "Face<%ld>", i + 1);
    labels[KeyToShortId(f->Key)] = buf;
   }

   // 2. Index all Edges ("Edge<1>" .. "Edge<N>")
   for (long i = 0; i < eCount; ++i)
   {
    IADEdgePtr e = edges->GetItem(i);
    sprintf_s(buf, "Edge<%ld>", i + 1);
    labels[KeyToShortId(e->Key)] = buf;
   }

   // 3. Index all Vertices ("Vertex<1>" .. "Vertex<N>")
   for (long i = 0; i < vCount; ++i)
   {
    IADVertexPtr v = verts->GetItem(i);
    sprintf_s(buf, "Vertex<%ld>", i + 1);
    labels[KeyToShortId(v->Key)] = buf;
   }

   printf("[Topology Indexed] %s: %ld Face(s), %ld Edge(s), %ld Vertex(es)\n",
          partName.c_str(), fCount, eCount, vCount);

   printf("*** label cache %.0f\n", ms(t0, clk::now()));
   return true;
  }

 // Convenience helper to look up any ShortId safely
 const char* GetLabel(unsigned int shortId, const char* fallback = "Unknown<?>") const
  {
   auto it = labels.find(shortId);
   return (it != labels.end()) ? it->second.c_str() : fallback;
  }
};

std::string GetComInterfaceName(IDispatch* pDisp)
{
 if (pDisp == nullptr) return "NULL";

 ITypeInfoPtr pTypeInfo = nullptr;
 if (FAILED(pDisp->GetTypeInfo(0, LOCALE_USER_DEFAULT, &pTypeInfo)) || pTypeInfo == nullptr)
 {
  return "NoTypeInfo";
 }

 BSTR bstrName = nullptr;
 if (FAILED(pTypeInfo->GetDocumentation(MEMBERID_NIL, &bstrName, nullptr, nullptr, nullptr)) ||
     bstrName == nullptr)
 {
  return "Unknown";
 }

 // Convert BSTR to std::string and free BSTR
 _bstr_t wrapper(bstrName, false); // false = take ownership and SysFreeString automatically
 return std::string((const char*)wrapper);
}

// Converts Alibre's ~150-byte SAFEARRAY Key into a compact, deterministic 8-char hex ID
unsigned int KeyToShortId(SAFEARRAY *psa)
{
 if (psa == nullptr)
  return 0;

 long lBound = 0, uBound = -1;
 SafeArrayGetLBound(psa, 1, &lBound);
 SafeArrayGetUBound(psa, 1, &uBound);

 unsigned char *pData = nullptr;
 if (FAILED(SafeArrayAccessData(psa, (void**)&pData)) || pData == nullptr)
 {
  SafeArrayDestroy(psa);
  return 0;
 }

 // 32-bit FNV-1a hash
 unsigned int hash = 2166136261u;
 long count = uBound - lBound + 1;
 for (long i = 0; i < count; ++i)
 {
  hash ^= pData[i];
  hash *= 16777619u;
 }

 SafeArrayUnaccessData(psa);
 SafeArrayDestroy(psa);

 return hash;
}
#if 0
// Builds a lookup table mapping ShortId -> Alibre UI label ("Face<1>", "Edge<14>", etc.)
std::unordered_map<unsigned int, std::string> BuildUiLabelMap(const IADSessionPtr& session)
{
 printf("BuildLabelMap");
 std::unordered_map<unsigned int, std::string> labelMap;

 IADPartSessionPtr part = session;
 if (part == nullptr || part->Bodies->Count == 0)
  return labelMap;

 auto body = part->Bodies->GetItem(0);

 IADFacesPtr faces = body->Faces;
 IADEdgesPtr edges = body->Edges;
 labelMap.reserve(faces->Count + edges->Count);

 // Map all Faces ("Face<1>", "Face<2>", ...)
 for (long i = 0; i < faces->Count; ++i)
 {
  IADFacePtr f = faces->GetItem(i);
  unsigned int id = KeyToShortId(f->Key);
  char lbl[80];
  sprintf_s(lbl, "Face<%ld>", i + 1);
  labelMap[id] = lbl;
 }

 // Map all Edges ("Edge<1>", "Edge<2>", ...)
 for (long i = 0; i < edges->Count; ++i)
 {
  IADEdgePtr e = edges->GetItem(i);
  auto id = KeyToShortId(e->Key);
  char lbl[80];
  sprintf_s(lbl, "Edge<%ld>", i + 1);
  labelMap[id] = lbl;
 }

#if 0
 for (const auto& pair : labelMap)
 {
  printf("%08X %s\n", pair.first, pair.second.c_str());
 }
#endif 
 return labelMap;
}
#endif

std::string KeyToString(SAFEARRAY *psa)
{
 if (psa == nullptr)
  return "NULL";

 long lBound = 0, uBound = -1;
 SafeArrayGetLBound(psa, 1, &lBound);
 SafeArrayGetUBound(psa, 1, &uBound);

 unsigned char *pData = nullptr;
 if (FAILED(SafeArrayAccessData(psa, (void**)&pData)) || pData == nullptr)
 {
  SafeArrayDestroy(psa);
  return "ERR";
 }

 std::string hexStr;
 char buf[4];
 for (long i = lBound; i <= uBound; ++i)
 {
  sprintf_s(buf, "%02X", pData[i - lBound]);
  hexStr += buf;
 }

 SafeArrayUnaccessData(psa);
 SafeArrayDestroy(psa); // Free the SAFEARRAY returned by COM getter
 return hexStr;
}

// Computes depth (mm) of a 3D point (cm) below the top face plane (origin_cm, unit normal)
double CalcDepthMm(const IADPointPtr& pt, const Vec3& topOriginCm, const Vec3& topNormal)
{
 Vec3 p = { pt->X, pt->Y, pt->Z };
 Vec3 delta = topOriginCm - p; // Inward along -topNormal gives positive depth
 return RoundMm10(delta.Dot(topNormal));
}

// Inspects an adjacent wall face and any stepped counterbore tiers below it
json ExtractWallDepthTiers(const IADFacePtr& startEdgeFace,
                           const IADEdgePtr& rimEdge,
                           const Vec3& topOriginCm,
                           const Vec3& topNormal,
                           const PartLabelCache& lCache,
                           std::unordered_set<unsigned int>& visitedFaces,
                           int tier = 1,
                           double currentMaxDepth = 0.0)
{

 json tiers = json::array();
 // printf("Enter ExtractWallDepthTiers (tier=%d): "
 //        "topOrigin=(%.4f, %.4f, %.4f) topNorm=(%.4f, %.4f, %.4f) adjFaces=%ld\n",
 //        tier,
 //        topOriginCm.x, topOriginCm.x, topOriginCm.z,
 //        topNormal.x, topNormal.y, topNormal.z,
 //        startEdgeFace->Loops->Count);
 // fflush(stdout);

 try
 {
  if (rimEdge == nullptr || tier > 8)
   return tiers;

  unsigned int parentFaceId = KeyToShortId(startEdgeFace->Key);
  IADFacesPtr adjFaces = rimEdge->Faces;

  for (long f = 0; f < adjFaces->Count; ++f)
  {
   IADFacePtr wallFace = adjFaces->GetItem(f);
   unsigned int wallId = KeyToShortId(wallFace->Key);

   // Skip the top/ledge face we came from, or already-visited faces
   if (wallId == parentFaceId || visitedFaces.count(wallId) > 0)
    continue;
   visitedFaces.insert(wallId);

   // 1. Measure min & max depth across all vertices on this wall face
   double minDepth = 1e18;
   double maxDepth = -1e18;

   // Measure min/max depth across all vertices AND circular/arc edge centers of wallFace
   auto updateDepthFromPoint = [&](const IADPointPtr& ptCm)
    {
     if (ptCm == nullptr)
      return;
     double dMm = CalcDepthMm(ptCm, topOriginCm, topNormal);
     if (dMm < minDepth)
      minDepth = dMm;
     if (dMm > maxDepth)
      maxDepth = dMm;
    };

   IADVerticesPtr verts = wallFace->Vertices;
   for (long v = 0; v < verts->Count; ++v)
   {
    updateDepthFromPoint(verts->GetItem(v)->Point);
   }

   IADEdgesPtr wEdges = wallFace->Edges;
   for (long e = 0; e < wEdges->Count; ++e)
   {
    IADEdgePtr wEdge = wEdges->GetItem(e);
    if (IADCirclePtr circ = wEdge->Geometry)
    {
     updateDepthFromPoint(circ->Center);
    }
    else if (IADCircularArcPtr arc = wEdge->Geometry)
    {
     updateDepthFromPoint(arc->Center);
    }
   }

   if (maxDepth <= currentMaxDepth + 0.01)
    continue;

   // 2. Identify wall surface type (CYLINDER, PLANE, CONE, OTHER) and diameter if cylindrical
   std::string surfType = "OTHER";
   double diameterMm = 0.0;

   if (IADCylinderPtr cyl = wallFace->Geometry)
   {
    surfType = "CYLINDER";
    diameterMm = RoundMm(cyl->Radius * 20.0); // Radius (cm) * 2 * 10 -> Diameter (mm)
   }
   else if (IADPlanePtr pln = wallFace->Geometry)
   {
    surfType = "PLANE";
   }
   else if (IADConePtr cone = wallFace->Geometry)
   {
    surfType = "CONE"; // Useful for spotting drill tip cones or countersinks!
   }

   json tierObj;
   tierObj["tier"] = tier;
   tierObj["wall_label"] = lCache.GetLabel(wallId, "Face<?>");
   tierObj["wall_hash"] = wallId;
   tierObj["surface_type"] = surfType;
   if (diameterMm > 0.0)
    tierObj["diameter_mm"] = diameterMm;
   tierObj["min_depth_mm"] = (minDepth <= maxDepth) ? minDepth : 0.0;
   tierObj["max_depth_mm"] = (minDepth <= maxDepth) ? maxDepth : 0.0;
   tierObj["is_flat_bottom"] = (std::fabs(maxDepth - minDepth) < 0.002);

   tiers.push_back(tierObj);
   //printf("tierObj" JSON_NL "%s\n", tierObj.dump(JSON_DUMP).c_str());
   fflush(stdout);

   // 3. Check if this wall connects to a horizontal ledge with inner loops (counterbore/stepped hole)
   IADLoopsPtr wallLoops = wallFace->Loops;
   for (long l = 0; l < wallLoops->Count; ++l)
   {
    IADLoopPtr wLoop = wallLoops->GetItem(l);
    IADEdgesPtr lEdges = wLoop->Edges;
    // printf("edge count %ld\n", wEdges->Count);
    for (long e = 0; e < lEdges->Count; ++e)
    {
     IADEdgePtr subEdge = lEdges->GetItem(e);

     IADFacesPtr nextFaces = subEdge->Faces;
     // printf("face count %ld\n", nextFaces->Count);
     for (long nf = 0; nf < nextFaces->Count; ++nf)
     {
      IADFacePtr candidateLedge = nextFaces->GetItem(nf);

      // unsigned int keyHash = KeyToShortId(candidateLedge->Key);
      // const char *label = lCache.GetLabel(keyHash);
      // printf("%s\n", label);
      // fflush(stdout);

      unsigned int ledgeId = KeyToShortId(candidateLedge->Key);
      if (visitedFaces.count(ledgeId) > 0)
       continue;

      if (IADPlanePtr ledgePln = candidateLedge->Geometry)
      {
       IADVectorPtr ln = ledgePln->Normal;
       Vec3 ledgeNorm = { ln->X, ln->Y, ln->Z };
       // Accept any parallel horizontal shelf/floor (+1.0 or -1.0);
       // upward climbs from the part bottom are blocked by (wallMaxDepth <= currentMaxDepth + 0.01)
       if (std::abs(ledgeNorm.Dot(topNormal)) > 0.999)
       //if (ledgeNorm.Dot(topNormal) > 0.999)
       {
        IADPointPtr lp = ledgePln->RootPoint;
        double shelfDepthMm = CalcDepthMm(lp, topOriginCm, topNormal);
        if (shelfDepthMm <= maxDepth + 0.01)
         continue;

        visitedFaces.insert(ledgeId);

        IADLoopsPtr shelfLoops = candidateLedge->Loops;
        for (long sl = 0; sl < shelfLoops->Count; ++sl)
        {
         IADLoopPtr sLoop = shelfLoops->GetItem(sl);
         if (sLoop->IsOuter == VARIANT_TRUE)
          continue; // Never jump to outer perimeter

         IADEdgesPtr innerEdges = sLoop->Edges;
         for (long ie = 0; ie < innerEdges->Count; ++ie)
         {
          IADEdgePtr innerHoleEdge = innerEdges->GetItem(ie);
          json deeperTiers = ExtractWallDepthTiers(
           candidateLedge, innerHoleEdge, topOriginCm, topNormal, lCache, visitedFaces, tier + 1, maxDepth
           );
          for (const auto& t : deeperTiers)
          {
           tiers.push_back(t);
          }
         }
        }
       }
      }

     }
    }
   }
  }

  // printf("tiers\n%s\n", tiers.dump().c_str());
  fflush(stdout);
 }
 catch (const _com_error& e)
 {
  printf("COM error in ExtractWallDepthTiers (tier %d): 0x%08X (%hs)\n",
         tier, (unsigned int) e.Error(), e.ErrorMessage());
  fflush(stdout);
 }
 catch (const std::exception& e)
 {
  printf("Std error in ExtractWallDepthTiers (tier %d): %s\n",
         tier, e.what());
  fflush(stdout);
 }
 return tiers;
}

void PrintEdgeInfo(int index, const IADEdgePtr& edge, const PartLabelCache& labelCache)
{
 if (edge == nullptr)
  return;

 // std::string keyBstr = KeyToString(edge->Key);
 // const char *key = keyBstr.c_str();

 unsigned int keyHash = KeyToShortId(edge->Key);

 bool isRev = (edge->IsSenseReversed == VARIANT_TRUE);

 IADCurvePtr curve = edge->Geometry;
 ADGeometryType cType = curve->CurveType;

 if (cType == ADGeometryType::ADGeometryType_AD_LINE)
 {
  IADPointPtr p1 = edge->StartVertex->Point;
  IADPointPtr p2 = edge->EndVertex->Point;
  
  printf("    %2d LINE   Key %-10s Rev=%-5s (%7.2f, %7.2f) -> (%7.2f, %7.2f) mm\n",
         index, labelCache.GetLabel(keyHash), isRev ? "true" : "false",
         p1->X * 10.0, p1->Y * 10.0, p2->X * 10.0, p2->Y * 10.0);

  // json lineObj;
  // lineObj["type"] = "LINE";
  // lineObj["ui_label"] = labelCache.GetLabel(keyHash);
  // lineObj["short_id"] = keyHash;
  // lineObj["is_reversed"] = isRev;
  // lineObj["p1"] = json::array({ RoundMm10(p1->X), RoundMm10(p1->Y), RoundMm10(p1->Z) });
  // lineObj["p2"] = json::array({ RoundMm10(p2->X), RoundMm10(p2->Y), RoundMm10(p1->Z) });
  // //entities.push_back(lineObj);
  // printf("lineObj" JSON_NL "%s\n", lineObj.dump(JSON_DUMP).c_str());

 }
 else if (cType == ADGeometryType::ADGeometryType_AD_CIRCLE)
 {
  // Smart pointer automatically performs COM QueryInterface to IADCircle
  IADCirclePtr circ = curve;
  IADPointPtr c = circ->Center;
  double r_mm = RoundMm10(circ->Radius);
  printf("    %2d CIRCLE Key %-10s Center (%7.2f, %7.2f) mm Dia %6.2f mm\n",
         index, labelCache.GetLabel(keyHash), c->X * 10.0, c->Y * 10.0, r_mm * 2.0);

  // json circleObj;
  // circleObj["type"] = "CIRCLE";
  // circleObj["ui_label"] = labelCache.GetLabel(keyHash);
  // circleObj["short_id"] = keyHash;
  // circleObj["is_outer"] = true;
  // circleObj["circle"] = json::array({ RoundMm10(c->X), RoundMm10(c->Y), RoundMm10(c->Z) });
  // circleObj["radius"] = r_mm;
  // //entities.push_back(circleObj);
  // printf("circleeObj" JSON_NL "%s\n", circleObj.dump(JSON_DUMP).c_str());

 }
 else if (cType == ADGeometryType::ADGeometryType_AD_CIRCULAR_ARC)
 {
  IADCircularArcPtr arc = curve;
  IADPointPtr c = arc->Center;
  double r_mm = RoundMm10(arc->Radius);
  IADPointPtr p1 = edge->StartVertex->Point;
  IADPointPtr p2 = edge->EndVertex->Point;
  printf("    %2d ARC    Key %-10s Rev %-5s (%7.2f, %7.2f) -> (%7.2f, %7.2f) mm "
         "Center (%7.2f, %7.2f) mm R %6.2f mm\n",
         index, labelCache.GetLabel(keyHash), isRev ? "true" : "false",
         p1->X * 10.0, p1->Y * 10.0, p2->X * 10.0, p2->Y * 10.0,
         c->X * 10.0, c->Y * 10.0, r_mm);

  // json arcObj;
  // arcObj["type"] = "ARC";
  // arcObj["ui_label"] = labelCache.GetLabel(keyHash);
  // arcObj["short_id"] = keyHash;
  // arcObj["is_rev"] = isRev;
  // arcObj["p1"] = json::array({ RoundMm10(p1->X), RoundMm10(p1->Y), RoundMm10(p1->Z) });
  // arcObj["p2"] = json::array({ RoundMm10(p2->X), RoundMm10(p2->Y), RoundMm10(p1->Z) });
  // arcObj["c"] = json::array({ RoundMm10(c->X), RoundMm10(c->Y), RoundMm10(c->Z) });
  // arcObj["radius"] = r_mm;
  // //entities.push_back(arcObj);
  // printf("arcObj" JSON_NL "%s\n", arcObj.dump(JSON_DUMP).c_str());

 }
 else
 {
  printf("    [%d] OTHER  Key=%08x CurveType=%d\n", index, keyHash, (int) cType);
 }
}

#if 0
void PrintSelectionDetails(const IObjectCollectorPtr& selection,
                           const std::unordered_map<unsigned int,
                           std::string>& uiLabels)
#else
 void PrintSelectionDetails(const IADSessionPtr& session, const PartLabelCache& labelCache,
                            bool enaDepthTiers=false)
#endif
{
#if 1
 IObjectCollectorPtr selection = session->SelectedObjects;
#endif

 long count = selection->Count;
 printf("\n============================================================\n");
 printf("Selection Changed: %ld item(s)\n", count);
 printf("==============================================================\n");

 for (long i = 0; i < count; ++i)
 {
#if 0
  IADTargetProxyPtr proxy = selection->GetItem(_variant_t(i));
#else
  // IDispatchPtr selectedItem = selection->GetItem(i);
  // IADTargetProxyPtr proxy = selectedItem;

  // IDispatchPtr rawEntity = selectedItem;
  IADTransformationPtr worldXform = nullptr;
  std::string occurrenceName;

#if 0
  // Check if the active session is an Assembly (selectedItem is an IADTargetProxy)
  if (IADTargetProxyPtr sPorxy = selectedItem; sPorxy != nullptr)
  {
   rawEntity = sPorxy->Target; // Unwrap the actual IADFacePtr / IADEdgePtr / IADVertexPtr
   if (IADOccurrencePtr occ = sPorxy->Occurrence; occ != nullptr)
   {
    worldXform = occ->WorldTransform;
    occurrenceName = (const char*)occ->Name;

    // Update label cache from the underlying Part session inside the occurrence
    if (IADSessionPtr partSess = occ->DesignSession)
    {
     labelCache.UpdateIfNeeded(partSess);
    }
   }
  }
  else
  {
   // Standalone Part session: update label cache directly from 'session'
   labelCache.UpdateIfNeeded(session);
  }
#endif
#endif
  IDispatchPtr selectedItem = selection->GetItem(_variant_t(i));
  IADTargetProxyPtr proxy = selectedItem; // QueryInterface

  IDispatchPtr target = (proxy != nullptr) ? proxy->Target : selectedItem;

  if (target != nullptr)
  {
   if (IADFacePtr face = target; face != nullptr)
   {
    // unsigned int keyHash = KeyToShortId(face->Key);
    IADLoopsPtr loops = face->Loops;


    std::string keyStr = KeyToString(face->Key);
    printf("\n[Item %ld] FACE Key=%s Total Loops=%ld\n",
           i + 1, keyStr.c_str(), loops->Count);

    // json faceObj;
    // faceObj["type"] = "FACE";
    // faceObj["ui_label"] = labelCache.GetLabel(keyHash);
    // faceObj["short_id"] = keyHash;

    if (IADPlanePtr plane = face->Geometry; plane != nullptr)
    {
     IADPointPtr origPt = plane->RootPoint;
     IADVectorPtr normVec = plane->Normal;

     // Vec3 topOriginCm = { origPt->X, origPt->Y, origPt->Z };
     // Vec3 topNormal   = Vec3{ normVec->X, normVec->Y, normVec->Z }.Normalized();

     // Convert RootPoint from Alibre's internal cm to mm (* 10.0)
     // Keep Normal as a unit vector (do NOT multiply by 10.0)
     // faceObj["is_planar"] = true;
     // faceObj["plane"] = {
     //  { "origin", json::array({ RoundMm10(origPt->X), RoundMm10(origPt->Y), RoundMm10(origPt->Z) }) },
     //  { "normal", json::array({ RoundMm(normVec->X), RoundMm(normVec->Y), RoundMm(normVec->Z) }) }
     // };
    }
    else
    {
     // Face is cylindrical, conical, spherical, or B-spline
     // faceObj["is_planar"] = false;
    }
    //entities.push_back(faceObj);
    // printf("faceObj" JSON_NL "%s\n", faceObj.dump(JSON_DUMP).c_str());

    auto t0 = clk::now();
    for (long l = 0; l < loops->Count; ++l)
    {
     IADLoopPtr loop = loops->GetItem(l);
     const char *loopKind = (loop->IsOuter == VARIANT_TRUE) ? "Outer Contour" : "Inner Hole/Pocket";
     IADEdgesPtr edges = loop->Edges;

     std::unordered_set<unsigned int> visitedFaces;
     visitedFaces.insert(KeyToShortId(face->Key));

     printf("\n  Loop %ld (%s) - %ld edge(s):\n", l + 1, loopKind, edges->Count);
     for (long e = 0; e < edges->Count; ++e)
     {
      auto t1 = clk::now();
      IADEdgePtr edge = edges->GetItem(e);
      PrintEdgeInfo(e + 1, edge, labelCache);
      printf("*** edge info %.0f\n", ms(t1, clk::now()));

      json depthTiers = json::array();
      if (enaDepthTiers)
      {
       IADPlanePtr topPln = face->Geometry;
       IADPointPtr root = topPln->RootPoint;
       Vec3 faceOriginCm = {RoundMm(root->X), RoundMm(root->Y), RoundMm(root->Z)};
       IADVectorPtr topN = topPln->Normal;
       Vec3 topNormal = { topN->X, topN->Y, topN->Z };

       auto t2 = clk::now();
       depthTiers = ExtractWallDepthTiers(face, edge, faceOriginCm, topNormal,
                                               labelCache, visitedFaces);
       printf("*** depth tiers %.0f\n", ms(t2, clk::now()));
      }

      json edgeJson;
      if (!depthTiers.empty())
      {
       edgeJson["depth_tiers"] = depthTiers;
      }
     }
    }
    printf(" loop time %f", ms(t0, clk::now()) );
   }
   else if (IADEdgePtr edge = target; edge != nullptr)
   {
    printf("\n[Item %ld] EDGE:\n", i + 1);
    PrintEdgeInfo(1, edge, labelCache);

   }
   else if (IADVertexPtr vert = target; vert != nullptr)
   {
    IADPointPtr pt = vert->Point;
    std::string keyStr = KeyToString(vert->Key);
    printf("\n[Item %ld] VERTEX Key=%s XYZ=(%7.2f, %7.2f, %7.2f) mm\n",
           i + 1, keyStr.c_str(), pt->X * 10.0, pt->Y * 10.0, pt->Z * 10.0);
   }
   else
   {
    printf("\n[Item %ld] OTHER OBJECT\n", i + 1);
   }
  }
  // else if (IADEdgePtr edge = targetEntity)
  // {
  //  unsigned int shortId = KeyToShortId(edge->Key);
  //  const char* uiName =  labelCache.GetLabel(shortId);
  //  printf("\n[Item %ld] EDGE | %-9s [%08X]\n", i + 1, uiName, shortId);
  //  auto t1 = clk::now();
  //  PrintEdgeInfo(1, edge, labelCache);
  //  printf("*** edge time %f\n", ms(t1, clk::now()));
  // }
  // else if (IADVertexPtr vert = targetEntity)
  // {
  //  unsigned int shortId = KeyToShortId(vert->Key);
  //  IADPointPtr pt = vert->Point;
  //
  //  printf("\n[Item %ld] VERTEX | [%08X] | XYZ=(%.3f, %.3f, %.3f) mm\n",
  //         i + 1, shortId, pt->X * 10.0, pt->Y * 10.0, pt->Z * 10.0);
  // }
  // else
  // {
  //  printf("\n[Item %ld] OTHER OBJECT\n", i + 1);
  // }
 }
}

//#include <atlsafe.h> // Or standard SAFEARRAY APIs from <oleauto.h>

struct Mat4x4
{
 double m[4][4] = {
  { 1.0, 0.0, 0.0, 0.0 },
  { 0.0, 1.0, 0.0, 0.0 },
  { 0.0, 0.0, 1.0, 0.0 },
  { 0.0, 0.0, 0.0, 1.0 }
 };
 bool isAssembly = false;
 std::string occurrenceName;

 // Reads Alibre's 16-double SAFEARRAY via xform->Array()
 static Mat4x4 FromAlibreTransform(const IADTransformationPtr& xform, const std::string& occName = "")
  {
   Mat4x4 res;
   res.occurrenceName = occName;
   if (xform == nullptr) return res;

   res.isAssembly = true;
   SAFEARRAY* psa = xform->Array();
   if (psa != nullptr)
   {
    double* d = nullptr;
    if (SUCCEEDED(SafeArrayAccessData(psa, reinterpret_cast<void**>(&d))) && d != nullptr)
    {
     // Detect Column-Major vs Row-Major:
     // Column-Major (Alibre/ACIS standard): translation is at d[12], d[13], d[14]
     // Row-Major: translation is at d[3], d[7], d[11]
     bool isColumnMajor = (std::fabs(d[3]) < 1e-9 && std::fabs(d[7]) < 1e-9 && std::fabs(d[11]) < 1e-9);

     if (isColumnMajor)
     {
      // Column 0 (X axis)
      res.m[0][0] = d[0];  res.m[1][0] = d[1];  res.m[2][0] = d[2];  res.m[3][0] = 0.0;
      // Column 1 (Y axis)
      res.m[0][1] = d[4];  res.m[1][1] = d[5];  res.m[2][1] = d[6];  res.m[3][1] = 0.0;
      // Column 2 (Z axis)
      res.m[0][2] = d[8];  res.m[1][2] = d[9];  res.m[2][2] = d[10]; res.m[3][2] = 0.0;
      // Column 3 (Translation in cm -> multiply by 10.0 for mm)
      res.m[0][3] = d[12] * 10.0;
      res.m[1][3] = d[13] * 10.0;
      res.m[2][3] = d[14] * 10.0;
      res.m[3][3] = 1.0;
     }
     else
     {
      // Row-Major fallback
      res.m[0][0] = d[0];  res.m[0][1] = d[1];  res.m[0][2] = d[2];  res.m[0][3] = d[3]  * 10.0;
      res.m[1][0] = d[4];  res.m[1][1] = d[5];  res.m[1][2] = d[6];  res.m[1][3] = d[7]  * 10.0;
      res.m[2][0] = d[8];  res.m[2][1] = d[9];  res.m[2][2] = d[10]; res.m[2][3] = d[11] * 10.0;
      res.m[3][0] = 0.0;   res.m[3][1] = 0.0;   res.m[3][2] = 0.0;   res.m[3][3] = 1.0;
     }

     SafeArrayUnaccessData(psa);
    }
    SafeArrayDestroy(psa);
   }
   return res;
  }

 // Transforms local point (cm) -> Assembly World point (mm)
 [[nodiscard]] Vec3 TransformPointCmToWorldMm(const IADPointPtr& ptCm) const
  {
   if (ptCm == nullptr) return { 0.0, 0.0, 0.0 };

   double x = ptCm->X * 10.0; // cm -> mm
   double y = ptCm->Y * 10.0;
   double z = ptCm->Z * 10.0;

   return {
    RoundMm(m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3]),
    RoundMm(m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3]),
    RoundMm(m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3])
   };
  }

 // Transforms local direction vector -> Assembly World unit vector (no translation)
 [[nodiscard]] Vec3 TransformNormal(const IADVectorPtr& vec) const
  {
   if (vec == nullptr) return { 0.0, 0.0, 0.0 };

   Vec3 v = {
    m[0][0] * vec->X + m[0][1] * vec->Y + m[0][2] * vec->Z,
    m[1][0] * vec->X + m[1][1] * vec->Y + m[1][2] * vec->Z,
    m[2][0] * vec->X + m[2][1] * vec->Y + m[2][2] * vec->Z
   };
   return v.Normalized();
  }

 [[nodiscard]] json ToJson() const
  {
   json j;
   j["is_assembly_occurrence"] = isAssembly;
   if (!occurrenceName.empty())
   {
    j["occurrence_name"] = occurrenceName;
   }
   j["matrix_mm"] = {
    { RoundMm(m[0][0]), RoundMm(m[0][1]), RoundMm(m[0][2]), RoundMm(m[0][3]) },
    { RoundMm(m[1][0]), RoundMm(m[1][1]), RoundMm(m[1][2]), RoundMm(m[1][3]) },
    { RoundMm(m[2][0]), RoundMm(m[2][1]), RoundMm(m[2][2]), RoundMm(m[2][3]) },
    { RoundMm(m[3][0]), RoundMm(m[3][1]), RoundMm(m[3][2]), RoundMm(m[3][3]) }
   };
   j["translation_mm"] = { RoundMm(m[0][3]), RoundMm(m[1][3]), RoundMm(m[2][3]) };
   return j;
  }
};

#if 0
struct Mat4x4
{
 double m[4][4] = {
  { 1.0, 0.0, 0.0, 0.0 },
  { 0.0, 1.0, 0.0, 0.0 },
  { 0.0, 0.0, 1.0, 0.0 },
  { 0.0, 0.0, 0.0, 1.0 }
 };
 bool isAssembly = false;
 std::string occurrenceName;

 // Reads Alibre's 16-double SAFEARRAY via xform->Array()
 static Mat4x4 FromAlibreTransform(const IADTransformationPtr& xform, const std::string& occName = "")
  {
   Mat4x4 res;
   res.occurrenceName = occName;
   if (xform == nullptr) return res;

   res.isAssembly = true;
   SAFEARRAY* psa = xform->Array();
   if (psa != nullptr)
   {
    double* d = nullptr;
    if (SUCCEEDED(SafeArrayAccessData(psa, reinterpret_cast<void**>(&d))) && d != nullptr)
    {
     // Alibre stores the 4x4 matrix in row-major order (16 doubles):
     // Translation components d[3], d[7], d[11] are in cm -> multiply by 10.0 for mm
     res.m[0][0] = d[0];  res.m[0][1] = d[1];  res.m[0][2] = d[2];  res.m[0][3] = d[3]  * 10.0;
     res.m[1][0] = d[4];  res.m[1][1] = d[5];  res.m[1][2] = d[6];  res.m[1][3] = d[7]  * 10.0;
     res.m[2][0] = d[8];  res.m[2][1] = d[9];  res.m[2][2] = d[10]; res.m[2][3] = d[11] * 10.0;
     res.m[3][0] = d[12]; res.m[3][1] = d[13]; res.m[3][2] = d[14]; res.m[3][3] = d[15];

     SafeArrayUnaccessData(psa);
    }
    SafeArrayDestroy(psa);
   }
   return res;
  }

 // Transforms a local point in cm -> Assembly World point in mm
 [[nodiscard]] Vec3 TransformPointCmToWorldMm(const IADPointPtr& ptCm) const
  {
   double x = ptCm->X * 10.0;
   double y = ptCm->Y * 10.0;
   double z = ptCm->Z * 10.0;

   return {
    RoundMm(m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3]),
    RoundMm(m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3]),
    RoundMm(m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3])
   };
  }

 // Transforms a local direction vector -> Assembly World unit vector (no translation)
 [[nodiscard]] Vec3 TransformNormal(const IADVectorPtr& vec) const
  {
   Vec3 v = {
    m[0][0] * vec->X + m[0][1] * vec->Y + m[0][2] * vec->Z,
    m[1][0] * vec->X + m[1][1] * vec->Y + m[1][2] * vec->Z,
    m[2][0] * vec->X + m[2][1] * vec->Y + m[2][2] * vec->Z
   };
   return v.Normalized();
  }

 // Serializes the 4x4 transform matrix (in mm) to JSON
 [[nodiscard]] json ToJson() const
  {
   json j;
   j["is_assembly_occurrence"] = isAssembly;
   if (!occurrenceName.empty())
   {
    j["occurrence_name"] = occurrenceName;
   }
   j["matrix_mm"] = {
    { RoundMm(m[0][0]), RoundMm(m[0][1]), RoundMm(m[0][2]), RoundMm(m[0][3]) },
    { RoundMm(m[1][0]), RoundMm(m[1][1]), RoundMm(m[1][2]), RoundMm(m[1][3]) },
    { RoundMm(m[2][0]), RoundMm(m[2][1]), RoundMm(m[2][2]), RoundMm(m[2][3]) },
    { RoundMm(m[3][0]), RoundMm(m[3][1]), RoundMm(m[3][2]), RoundMm(m[3][3]) }
   };
   j["translation_mm"] = { RoundMm(m[0][3]), RoundMm(m[1][3]), RoundMm(m[2][3]) };
   return j;
  }
};
#endif

json AddEdgeInfo(const IADEdgePtr& edge, const Mat4x4& xForm, PartLabelCache& lCache)
{
 if (edge == nullptr)
  return nullptr;

 // std::string keyBstr = KeyToString(edge->Key);
 // const char *key = keyBstr.c_str();

 unsigned int keyHash = KeyToShortId(edge->Key);

 bool isRev = (edge->IsSenseReversed == VARIANT_TRUE);

 IADCurvePtr curve = edge->Geometry;
 ADGeometryType cType = curve->CurveType;

 if (cType == ADGeometryType::ADGeometryType_AD_LINE)
 {
  // IADPointPtr p1 = edge->StartVertex->Point;
  // IADPointPtr p2 = edge->EndVertex->Point;

  json lineObj;
  lineObj["type"] = "LINE";
  lineObj["ui_label"] = lCache.GetLabel(keyHash);
  lineObj["short_id"] = keyHash;
  lineObj["is_reversed"] = isRev;
  // lineObj["p1"] = json::array({ RoundMm10(p1->X), RoundMm10(p1->Y), RoundMm10(p1->Z) });
  // lineObj["p2"] = json::array({ RoundMm10(p2->X), RoundMm10(p2->Y), RoundMm10(p1->Z) });
  lineObj["p1"] = xForm.TransformPointCmToWorldMm(edge->StartVertex->Point).ToJson();;
  lineObj["p2"] = xForm.TransformPointCmToWorldMm(edge->EndVertex->Point).ToJson();;
  //printf("lineObj" JSON_NL "%s\n", lineObj.dump(JSON_DUMP).c_str());
  return lineObj;
 }
 else if (cType == ADGeometryType::ADGeometryType_AD_CIRCLE)
 {
  // Smart pointer automatically performs COM QueryInterface to IADCircle
  IADCirclePtr circ = curve;
  //IADPointPtr c = circ->Center;
  double r_mm = RoundMm10(circ->Radius);

  json circleObj;
  circleObj["type"] = "CIRCLE";
  circleObj["ui_label"] = lCache.GetLabel(keyHash);
  circleObj["short_id"] = keyHash;
  circleObj["is_outer"] = true;
  //circleObj["c"] = json::array({ RoundMm10(c->X), RoundMm10(c->Y), RoundMm10(c->Z) });
  circleObj["center"] = xForm.TransformPointCmToWorldMm(circ->Center).ToJson();;
  circleObj["radius"] = r_mm;
  // printf("circleObj" JSON_NL "%s\n", circleObj.dump(JSON_DUMP).c_str());
  return circleObj;
 }
 else if (cType == ADGeometryType::ADGeometryType_AD_CIRCULAR_ARC)
 {
  IADCircularArcPtr arc = curve;
  // Inside your ARC serialization block (coordinates in cm -> * 10.0 for mm):

  IADPointPtr startPt = edge->StartVertex->Point;
  IADPointPtr endPt   = edge->EndVertex->Point;

  double angle1 = curve->ParamAtPoint(startPt);
  double angle2 = curve->ParamAtPoint(endPt);

  constexpr double TWO_PI = 6.28318530717958647692;
  // bool isRev = (edge->IsSenseReversed == VARIANT_TRUE);

  double midParam;
  if (!isRev)
  {
   // Edge runs forward (increasing parameter t from t1 to t2)
   if (angle2 < angle1)
    angle2 += TWO_PI;
   midParam = 0.5 * (angle1 + angle2);
  }
  else
  {
   // Edge runs backward (decreasing parameter t from t1 down to t2)
   if (angle1 < angle2)
    angle1 += TWO_PI;
   midParam = 0.5 * (angle1 + angle2);
  }

  if (midParam >= TWO_PI)
   midParam -= TWO_PI;

  IADPointPtr midPt = curve->PointAtParam(midParam);

  double r_mm = RoundMm10(arc->Radius);

  json arcObj;
  arcObj["type"]     = "ARC";
  arcObj["ui_label"] = lCache.GetLabel(keyHash);
  arcObj["short_id"] = keyHash;
  arcObj["is_rev"]   = isRev;
  arcObj["p1"]    = xForm.TransformPointCmToWorldMm(edge->StartVertex->Point).ToJson();;
  arcObj["p2"]    = xForm.TransformPointCmToWorldMm(edge->EndVertex->Point).ToJson();;
  arcObj["p_mid"] = xForm.TransformPointCmToWorldMm(midPt).ToJson();;
  arcObj["c"]     = xForm.TransformPointCmToWorldMm(arc->Center).ToJson();;
  // arcObj["p1"] = json::array({ RoundMm10(p1->X), RoundMm10(p1->Y), RoundMm10(p1->Z) });
  // arcObj["p2"] = json::array({ RoundMm10(p2->X), RoundMm10(p2->Y), RoundMm10(p1->Z) });
  // arcObj["c"] = json::array({ RoundMm10(c->X), RoundMm10(c->Y), RoundMm10(c->Z) });
  arcObj["radius"] = r_mm;
  // printf("arcObj" JSON_NL "%s\n", arcObj.dump(JSON_DUMP).c_str());
  return arcObj;
 }
 else
 {
 }
 return nullptr;
}

json BuildSelectionJson(const IADSessionPtr& session, PartLabelCache& lCache,
                        bool enaDepthTiers=false)
{
 auto selection = session->SelectedObjects;
 std::string currentName = (const char*)session->Name;
 long count = selection->Count;

 json resp = json::array();

 for (long i = 0; i < count; ++i)
 {
  IDispatchPtr selectedItem = selection->GetItem(i);
  IADTargetProxyPtr proxy = selectedItem;

  IDispatchPtr rawEntity = selectedItem;
  IADTransformationPtr worldXform = nullptr;

  Mat4x4 worldMat;

  // Check if the active session is an Assembly (selectedItem is an IADTargetProxy)
  if (IADTargetProxyPtr prxy = selectedItem; prxy != nullptr)
  {
   rawEntity = prxy->Target; // Unwrap the actual IADFacePtr / IADEdgePtr / IADVertexPtr
   if (IADOccurrencePtr occ = prxy->Occurrence; occ != nullptr)
   {
    if (worldXform = occ->WorldTransform; worldXform != nullptr)
    {
     std::string occurrenceName = (const char*)occ->Name;
     worldMat = Mat4x4::FromAlibreTransform(occ->WorldTransform, occurrenceName);
    }
    // Update label cache from the underlying Part session inside the occurrence
    if (IADSessionPtr partSess = occ->DesignSession)
    {
     lCache.UpdateIfNeeded(partSess);
    }
   }
  }
  else
  {
   // Standalone Part session: update label cache directly from 'session'
   lCache.UpdateIfNeeded(session);
  }

  IDispatchPtr target = (proxy != nullptr) ? proxy->Target : selectedItem;
  if (target != nullptr)
  {
   if (IADFacePtr face = target; face != nullptr)
   {
    unsigned int keyHash = KeyToShortId(face->Key);
    IADLoopsPtr loops = face->Loops;

    json faceObj;
    // Attach the matrix JSON if inside an assembly:
    if (worldMat.isAssembly)
    {
     json tmp = worldMat.ToJson();
     printf("\nTransformation Matrix\n%s\n", tmp.dump().c_str());
     json matrixObj;
     matrixObj["world_transform"] = tmp;
     faceObj["world_transform"] = worldMat.ToJson();
    }

    faceObj["type"] = "FACE";
    faceObj["ui_label"] = lCache.GetLabel(keyHash);
    faceObj["short_id"] = keyHash;

    if (IADPlanePtr plane = face->Geometry; plane != nullptr)
    {
     // IADPointPtr origPt = plane->RootPoint;
     // IADVectorPtr normVec = plane->Normal;

     // Transform points and normals cleanly:
     Vec3 worldPtMm   = worldMat.TransformPointCmToWorldMm(plane->RootPoint);
     Vec3 worldNorm   = worldMat.TransformNormal(plane->Normal);

     // Convert RootPoint from Alibre's internal cm to mm (* 10.0)
     // Keep Normal as a unit vector (do NOT multiply by 10.0)
     faceObj["is_planar"] = true;
     faceObj["plane"] = {
      { "origin", worldPtMm.ToJson() },
      { "normal", worldNorm.ToJson() },
     };
    }
    else
    {
     // Face is cylindrical, conical, spherical, or B-spline
     faceObj["is_planar"] = false;
    }

    json loopsArray = json::array();
    for (long l = 0; l < loops->Count; ++l)
    {
     IADLoopPtr loop = loops->GetItem(l);
     bool isOuter = (loop->IsOuter == VARIANT_TRUE);
     const char *loopKind = (loop->IsOuter == VARIANT_TRUE) ? "Outer Contour" : "Inner Hole/Pocket";
     IADEdgesPtr edges = loop->Edges;

     json loopJson;
     loopJson["loop_index"] = l;
     loopJson["is_outer"] = isOuter;

     std::unordered_set<unsigned int> visitedFaces;
     visitedFaces.insert(KeyToShortId(face->Key));

     printf("\n  Loop %ld (%s) - %ld edge(s):\n", l + 1, loopKind, edges->Count);
     json edgeList = json::array();
     for (long e = 0; e < edges->Count; ++e)
     {
      IADEdgePtr edge = edges->GetItem(e);
      json edgeJson = AddEdgeInfo(edge, worldMat, lCache);
      if (!edgeJson.is_null())
      {
       // printf("ExtractWallDepthTiers\n");
       // fflush(stdout);

       json depthTiers = json::array();
       if (enaDepthTiers)
       {
        IADPlanePtr topPln = face->Geometry;
        IADPointPtr root = topPln->RootPoint;
        Vec3 faceOriginCm = {RoundMm(root->X), RoundMm(root->Y), RoundMm(root->Z)};
        IADVectorPtr topN = topPln->Normal;
        Vec3 topNormal = { topN->X, topN->Y, topN->Z };

        depthTiers = ExtractWallDepthTiers(face, edge, faceOriginCm, topNormal,
                                           lCache, visitedFaces);
       }
       if (!depthTiers.empty())
       {
        // printf("add depthTiers to edge\n");
        // fflush(stdout);
        edgeJson["depth_tiers"] = depthTiers;
       }

       edgeList.push_back(edgeJson);
      }
      faceObj["edges"] = edgeList;
     } /* for edges */

     loopJson["edges"] = edgeList;
     loopsArray.push_back(loopJson);
    } /* for loops */

    faceObj["loops"] = loopsArray;

    // printf("faceObj\n%s\n", faceObj.dump().c_str());
    // fflush(stdout);
    // printf("resp from BuildSelectionJson\n%s\n", resp.dump().c_str());
    // fflush(stdout);

    resp.push_back(faceObj);
    
   } /* for faces */
  } /* if target */
 } /* for selections */

 //return json::array({ selectionKeys.begin(), selectionKeys.end() });
 return resp;
}

json BuildSelectedEdgesJson(const IADSessionPtr& session, PartLabelCache& lCache)
{
 auto selection = session->SelectedObjects;
 long count = selection->Count;

 json resp = json::array();

 for (long i = 0; i < count; ++i)
 {
  IDispatchPtr selectedItem = selection->GetItem(_variant_t(i));
  IADTargetProxyPtr proxy = selectedItem;

  Mat4x4 worldMat;

  // 1. Resolve Assembly Occurrence & Transform (if applicable)
  if (proxy != nullptr)
  {
   if (IADOccurrencePtr occ = proxy->Occurrence; occ != nullptr)
   {
    if (occ->WorldTransform != nullptr)
    {
     std::string occurrenceName = (const char*)occ->Name;
     worldMat = Mat4x4::FromAlibreTransform(occ->WorldTransform, occurrenceName);
    }
    // Update label cache from underlying Part inside the occurrence
    if (IADSessionPtr partSess = occ->DesignSession)
    {
     lCache.UpdateIfNeeded(partSess);
    }
   }
  }
  else
  {
   // Standalone Part session
   lCache.UpdateIfNeeded(session);
  }

  // 2. Unwrap target entity and filter for Edges
  IDispatchPtr target = (proxy != nullptr) ? proxy->Target : selectedItem;
  if (target != nullptr)
  {
   if (IADEdgePtr edge = target; edge != nullptr)
   {
    json edgeJson = AddEdgeInfo(edge, worldMat, lCache);
    if (!edgeJson.is_null())
    {
     // Include occurrence transform details if inside an assembly
     if (worldMat.isAssembly)
     {
      edgeJson["world_transform"] = worldMat.ToJson();
     }

     // Attach adjacent face references (useful for CAM/chamfers/fillets)
     IADFacesPtr adjFaces = edge->Faces;
     if (adjFaces != nullptr && adjFaces->Count > 0)
     {
      json faceRefs = json::array();
      for (long f = 0; f < adjFaces->Count; ++f)
      {
       IADFacePtr adjFace = adjFaces->GetItem(f);
       unsigned int fHash = KeyToShortId(adjFace->Key);
       faceRefs.push_back({
	 { "short_id", fHash },
	 { "ui_label", lCache.GetLabel(fHash) }
	});
      }
      edgeJson["adjacent_faces"] = faceRefs;
     }

     resp.push_back(edgeJson);
    }
   }
  }
 }

 return resp;
}

json SelectEntityInAlibre(
 const IADRootPtr &root,
 const IADSessionPtr &session,
 unsigned int targetShortId,
 const std::string &occurrenceName = "")
{
 json resp;
 if (root == nullptr || session == nullptr)
 {
  resp["status"] = "error";
  resp["message"] = "No active Alibre session";
  return resp;
 }

 IObjectCollectorPtr collector = root->NewObjectCollector();
 IADPartSessionPtr targetPart = nullptr;
 IADOccurrencePtr targetOcc = nullptr;

 // 1. Resolve the underlying Part session (either Assembly occurrence or standalone Part)
 if (IADAssemblySessionPtr asmSess = session)
 {
  IADOccurrencesPtr occs = asmSess->RootOccurrence->Occurrences;
  for (long i = 0; i < occs->Count; ++i)
  {
   IADOccurrencePtr occ = occs->GetItem(i);
   if (occ != nullptr && std::string((const char *) occ->Name) == occurrenceName)
   {
    targetOcc = occ;
    targetPart = occ->DesignSession;
    break;
   }
  }
 }
 else
 {
  targetPart = session;
 }

 if (targetPart == nullptr)
 {
  resp["status"] = "error";
  resp["message"] = "Target part or occurrence not found";
  return resp;
 }

 // 2. Search faces and edges in targetPart for the matching short_id
 IDispatchPtr foundObj = nullptr;
 IADBodyPtr body = targetPart->Bodies->GetItem(0);

 IADFacesPtr faces = body->Faces;
 for (long f = 0; f < faces->Count && foundObj == nullptr; ++f)
 {
  IADFacePtr face = faces->GetItem(f);
  if (KeyToShortId(face->Key) == targetShortId)
  {
   foundObj = face;
  }
 }

 IADEdgesPtr edges = body->Edges;
 for (long e = 0; e < edges->Count && foundObj == nullptr; ++e)
 {
  IADEdgePtr edge = edges->GetItem(e);
  if (KeyToShortId(edge->Key) == targetShortId)
  {
   foundObj = edge;
  }
 }

 if (foundObj == nullptr)
 {
  resp["status"] = "error";
  resp["message"] = "Entity short_id not found in part";
  return resp;
 }

 // 3. Wrap in IADTargetProxy if inside an assembly, then select in viewport
 if (targetOcc != nullptr)
 {
  IADTargetProxyPtr proxy = session->NewTargetProxy(targetOcc, foundObj);
  collector->Add(proxy);
 }
 else
 {
  collector->Add(foundObj);
 }

 session->Select(collector);

 resp["status"] = "ok";
 resp["selected_short_id"] = targetShortId;
 return resp;
}

#if defined(TEST)

// void ClearSelectionInAlibre(const IADRootPtr& root, const IADSessionPtr& session)
// {
//  if (root != nullptr && session != nullptr)
//  {
//   IObjectCollectorPtr emptyCollector = root->NewObjectCollector();
//   session->Select(emptyCollector);
//  }
// }

void StepThroughJsonInAlibre(const IADRootPtr &root,
                             const IADSessionPtr &session,
                             const json &selectionJson)
{
 // Automatically clears selection whenever StepThroughJsonInAlibre returns
 struct ClearOnExit
 {
  IADRootPtr r;
  IADSessionPtr s;
  ~ClearOnExit()
   {
    if (r != nullptr && s != nullptr)
    {
     IObjectCollectorPtr empty = r->NewObjectCollector();
     s->Select(empty);
    }
    printf("\n--- Finished stepping through all JSON elements ---\n");
    fflush(stdout);
   }
 } clearGuard{ root, session };

 auto waitForNextOrQuit = [](const std::string &label, const json &itemJson) -> bool
  {
   printf("\n========================================\n");
   printf("HIGHLIGHTING: %s\n", label.c_str());
   printf("========================================\n");
   printf("%s\n", PrettyPrintJsonPacked /*PrettyPrintCompactCoords*/ (itemJson).c_str());
   printf("\n[Enter] Next  |  [q + Enter] Quit step-through: ");

   std::string line;
   std::getline(std::cin, line);
   return !(line == "q" || line == "Q");
  };

 int index = 0;
 for (const auto &faceObj: selectionJson)
 {
  std::string occName;
  if (faceObj.contains("world_transform") && faceObj["world_transform"].contains("occurrence_name"))
  {
   occName = faceObj["world_transform"]["occurrence_name"].get<std::string>();
  }

  // 1. Highlight the Face itself
  if (faceObj.contains("short_id"))
  {
   unsigned int faceId = faceObj["short_id"].get<unsigned int>();
   SelectEntityInAlibre(root, session, faceId, occName);
   std::string label = faceObj.value("ui_label", "Face") + " (Parent Face)";
   if (!waitForNextOrQuit(label, faceObj))
    return;
  }

  // 2. Walk every Loop -> Edge -> Depth Tier
  if (faceObj.contains("loops"))
  {
   for (const auto &loopObj: faceObj["loops"])
   {
    int loopIdx = loopObj.value("loop_index", 0);
    bool isOuter = loopObj.value("is_outer", false);
    std::string loopTag = "Loop " + std::to_string(loopIdx) + (isOuter ? " [Outer]" : " [Inner]");

    if (!loopObj.contains("edges"))
     continue;

    for (const auto &edgeObj: loopObj["edges"])
    {
     unsigned int edgeId = edgeObj.value("short_id", 0u);
     if (edgeId != 0)
     {
      SelectEntityInAlibre(root, session, edgeId, occName);
      std::string edgeLabel = loopTag + " -> " + edgeObj.value("ui_label", "Edge");
      if (!waitForNextOrQuit(edgeLabel, edgeObj))
       return;
     }

     // 3. Also highlight each Depth Tier's vertical wall face!
     if (edgeObj.contains("depth_tiers"))
     {
      for (const auto &tierObj: edgeObj["depth_tiers"])
      {
       unsigned int wallId = tierObj.value("wall_hash", 0u);
       if (wallId != 0)
       {
        SelectEntityInAlibre(root, session, wallId, occName);
        printf("index %d\n", index);
        index += 1;
        std::string tierLabel = edgeObj.value("ui_label", "Edge")
         + " -> Tier " + std::to_string(tierObj.value("tier", 0))
         + " Wall (" + tierObj.value("wall_label", "") + ")";
        if (!waitForNextOrQuit(tierLabel, tierObj))
         return;
       }
      }
     }
    }
   }
  }
 }
}

int main()
{
 PlaneProjector2D plane2D;

 SetConsoleOutputCP(CP_UTF8);

 CoInitialize(nullptr);

 printf("Waiting for Alibre Design to start...\n");
 IAutomationHookPtr hook = nullptr;

 // 1. Poll until Alibre Design is running

 while (hook == nullptr)
 {
  HRESULT hr = hook.GetActiveObject(__uuidof(AutomationHook));
  if (FAILED(hr) || hook == nullptr)
  {
   Sleep(500);
  }
 }
 printf("Connected to Alibre Design!\n");

 std::string lastPartName;

 printf("Waiting for an open part and selections (Press Ctrl+C to exit)...\n");

 std::vector<unsigned int> lastSelectionKeys;

 // 2. Continuous loop watching for open part & selection changes

 while (true)
 {
  try
  {
   IADRootPtr root = hook->Root;
   IADSessionsPtr sessions = root->Sessions;

   if (sessions->Count == 0)
   {
    if (!lastPartName.empty())
    {
     printf("\n[Part Closed] Waiting for a part to open...\n");
     lastPartName.clear();
     lastSelectionKeys.clear();
    }
    Sleep(300);
    continue;
   }

   // Get active session (IADSession exposes Name and SelectedObjects directly)
   IADSessionPtr session = sessions->GetItem(_variant_t((long) 0));
   std::string currentPartName = (const char *) session->Name;

   PartLabelCache labelCache;

   labelCache.UpdateIfNeeded(session);

   if (currentPartName != lastPartName)
   {
    lastPartName = currentPartName;
    lastSelectionKeys.clear();
    const char* tmp = lastPartName.c_str();
    printf("\n[Active Part] %s — Click a face, edge, or vertex in Alibre.\n", tmp);
   }

   // Build signature of current selection keys to detect changes
   IObjectCollectorPtr selection = session->SelectedObjects;

   std::vector<unsigned int> currentKeys;
   for (long i = 0; i < selection->Count; ++i)
   {
    // IADTargetProxyPtr proxy = selection->GetItem(_variant_t(i));
    // if (IDispatchPtr target = proxy->Target; target != nullptr)

    IDispatchPtr selectedItem = selection->GetItem(_variant_t(i));
    IADTargetProxyPtr proxy = selectedItem;
    IDispatchPtr target = (proxy != nullptr) ? proxy->Target : selectedItem;

    if (target != nullptr)
    {
     if (IADFacePtr face = target; face != nullptr)
     {
      currentKeys.push_back(0x10000000u ^ KeyToShortId(face->Key));
     }
     else if (IADEdgePtr edge = target; edge != nullptr)
     {
      currentKeys.push_back(0x20000000u ^ KeyToShortId(edge->Key));
     }
     else if (IADVertexPtr vert = target; vert != nullptr)
     {
      currentKeys.push_back(0x30000000u ^ KeyToShortId(vert->Key));
     }
     else
     {
      // Prints the exact runtime COM interface name if anything else is clicked
      BSTR typeName = nullptr;
      ITypeInfoPtr typeInfo = nullptr;
      if (SUCCEEDED(target->GetTypeInfo(0, LOCALE_USER_DEFAULT, &typeInfo)) && typeInfo != nullptr)
      {
       typeInfo->GetDocumentation(MEMBERID_NIL, &typeName, nullptr, nullptr, nullptr);
       printf("[Debug] Unhandled selection type: %S\n", typeName);
       SysFreeString(typeName);
      }
      currentKeys.push_back(0xFFFFFFFFu);
     }
    }
   }

   if (currentKeys != lastSelectionKeys)
   {
    lastSelectionKeys = currentKeys;
    if (!currentKeys.empty())
    {
     // auto uiLabels = BuildUiLabelMap(session);

     PrintSelectionDetails(session, labelCache, false);

     // json selectionJson = BuildSelectionJson(session, labelCache, false);
     json selectionJson = BuildSelectedEdgesJson(session, labelCache);

     StepThroughJsonInAlibre(root, session, selectionJson);

     // IADTargetProxyPtr proxy = selection->GetItem(_variant_t(0));
     //
     // if (IDispatchPtr target = proxy->Target; target != nullptr)
     // {
     IDispatchPtr item0 = selection->GetItem(_variant_t(0L));
     IADTargetProxyPtr proxy0 = item0;
     IDispatchPtr target0 = (proxy0 != nullptr) ? proxy0->Target : item0;
     if (IADFacePtr face = target0; face != nullptr)
     {
      plane2D.InitFromFace(face);
     }
    }
    // }
    // else
    // {
    //  printf("\n[Selection Cleared]\n");
    // }
   }
  }
  // ReSharper disable once CppDeclaratorNeverUsed
  catch (const _com_error &e)
  {
   // Handles transient COM busy states while dragging/rotating in Alibre
   Sleep(200);
  }


  Sleep(150);
 }

 // ReSharper disable once CppUnreachableCode
 CoUninitialize();
 return 0;
}

#else

// Single command entry point shared by both CLI (.exe) and Python (.dll)
std::string ExecuteCommand(const std::string& commandJson)
{
 // Persistent state kept alive in memory across DLL calls from Python
 thread_local bool g_comInitialized = false;
 thread_local PartLabelCache dllLabelCache;

 if (!g_comInitialized)
 {
  // COINIT_APARTMENTTHREADED works safely alongside wxPython's GUI thread
  CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
  g_comInitialized = true;
 }

 try
 {
  json req = commandJson.empty() ? json::object() : json::parse(commandJson);
  std::string cmd = req.value("command", "extract_selection");
  bool enaDepthTiers = req.value("depth_tiers", false);

  printf("call from python %s depth_tiers %d\n", cmd.c_str(), enaDepthTiers);
  fflush(stdout);

  if (cmd == "ping")
  {
   json resp = {
    { "status", "ok" },
    { "message", "Alibre C++ bridge ready" }
   };
   return resp.dump();
  }
  
  else if (cmd == "extract_selection")
  {
   // 1. Connect to AlibreX.AutomationHook
   IAutomationHookPtr hook;
   HRESULT hr = hook.GetActiveObject(__uuidof(AutomationHook));
   if (FAILED(hr) || hook == nullptr)
   {
    json resp = json({
      { "status", "error" },
      { "message", "Alibre Design is not running" }
     });
    return resp.dump();
   }

   IADRootPtr root = hook->Root;
   IADSessionsPtr sessions = root->Sessions;
   if (sessions == nullptr || sessions->Count == 0)
   {
    json resp =json ({
      { "status", "error" },
      { "message", "No open session in Alibre" }
     });
    return resp.dump();
   }

   IADSessionPtr session = sessions->GetItem(_variant_t(0L));
   dllLabelCache.UpdateIfNeeded(session);

   // 2. Call your existing JSON builder on session->SelectedObjects
   //    and return the resulting JSON string!
   json e = BuildSelectionJson(session, dllLabelCache, enaDepthTiers);
   json resp;
   resp["status"] = "ok";
   resp["part"] = (const char*)session->Name;
   resp["entities"] = e;

   printf("open output file\n");
   fflush(stdout);

   // Inside ExecuteCommand (or BuildSelectionJson) right before returning:
   std::ofstream outFile(R"(C:\Development\Python\Pnc\Alibre\lastSelection.json)");
   if (outFile.is_open())
   {
    outFile << resp.dump(2); // 2-space pretty-printed JSON for easy reading in an editor
    outFile.close();
   }

   printf("output done\n");
   fflush(stdout);

   return resp.dump();
  }

  else if (cmd == "edge_selection")
  {
   IAutomationHookPtr hook;
   HRESULT hr = hook.GetActiveObject(__uuidof(AutomationHook));
   if (FAILED(hr) || hook == nullptr)
   {
    json resp = json({
      { "status", "error" },
      { "message", "Alibre Design is not running" }
     });
    return resp.dump();
   }

   IADRootPtr root = hook->Root;
   IADSessionsPtr sessions = root->Sessions;
   if (sessions == nullptr || sessions->Count == 0)
   {
    json resp =json ({
      { "status", "error" },
      { "message", "No open session in Alibre" }
     });
    return resp.dump();
   }

   IADSessionPtr session = sessions->GetItem(_variant_t(0L));
   dllLabelCache.UpdateIfNeeded(session);

   // 2. Call your existing JSON builder on session->SelectedObjects
   //    and return the resulting JSON string!
   json e = BuildSelectedEdgesJson(session, dllLabelCache);
   json resp;
   resp["status"] = "ok";
   resp["part"] = (const char*)session->Name;
   resp["entities"] = e;

   printf("open output file\n");
   fflush(stdout);

   // Inside ExecuteCommand (or BuildSelectionJson) right before returning:
   std::ofstream outFile(R"(C:\Development\Python\Pnc\Alibre\lastEdge.json)");
   if (outFile.is_open())
   {
    outFile << resp.dump(2); // 2-space pretty-printed JSON for easy reading in an editor
    outFile.close();
   }

   printf("output done\n");
   fflush(stdout);

   return resp.dump();
  }

  json resp = json({
    { "status", "error" },
    { "message", "Unknown command: " + cmd }
   });
  return resp.dump();
 }
 catch (const _com_error& e)
 {
  json resp = json({
    { "status", "error" },
    { "message", std::string("COM error: ") + (const char*) e.ErrorMessage() }
   });
  return resp.dump();
 }
 catch (const std::exception& e)
 {
  json resp = json({
    { "status", "error" },
    { "message", std::string("C++ error: ") + e.what() }
   });
  return resp.dump(2);
 }
}

#if defined(BUILD_AS_DLL)

extern "C" __declspec(dllexport) const char* RunAlibreCommand(const char* commandJson)
{
 std::string input = (commandJson != nullptr) ? commandJson : "";
 std::string output = ExecuteCommand(input);

 char* buffer = new char[output.size() + 1];
 strcpy_s(buffer, output.size() + 1, output.c_str());
 return buffer;
}

extern "C" __declspec(dllexport) void FreeAlibreString(const char* ptr)
{
 delete[] ptr;
}

#else

int main()
{
 SetConsoleOutputCP(CP_UTF8);
 // Your existing CLI loop can call ExecuteCommand(R"({"command":"extract_selection"})")
 const std::string out = ExecuteCommand(
 R"({"command":"extract_selection","depth_tiers":false})");
 printf("%s\n", out.c_str());
 return 0;
}

#endif

#endif
