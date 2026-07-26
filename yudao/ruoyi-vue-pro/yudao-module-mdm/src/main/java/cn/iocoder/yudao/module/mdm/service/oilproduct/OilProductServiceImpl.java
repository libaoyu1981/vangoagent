package cn.iocoder.yudao.module.mdm.service.oilproduct;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.oilproduct.OilProductConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct.OilProductDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.oilproduct.OilProductMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class OilProductServiceImpl implements OilProductService {

    @Resource
    private OilProductMapper oilProductMapper;

    @Override
    public Long createOilProduct(OilProductSaveReqVO createReqVO) {
        validateOilCodeUnique(null, createReqVO.getOilCode());
        OilProductDO oilProduct = OilProductConvert.INSTANCE.convert(createReqVO);
        oilProductMapper.insert(oilProduct);
        return oilProduct.getId();
    }

    @Override
    public void updateOilProduct(OilProductSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateOilCodeUnique(updateReqVO.getId(), updateReqVO.getOilCode());
        OilProductDO updateObj = OilProductConvert.INSTANCE.convert(updateReqVO);
        oilProductMapper.updateById(updateObj);
    }

    @Override
    public void deleteOilProduct(Long id) {
        validateExists(id);
        oilProductMapper.deleteById(id);
    }

    @Override
    public void deleteOilProductList(List<Long> ids) {
        oilProductMapper.deleteBatchIds(ids);
    }

    @Override
    public OilProductDO getOilProduct(Long id) {
        return oilProductMapper.selectById(id);
    }

    @Override
    public PageResult<OilProductDO> getOilProductPage(OilProductPageReqVO pageReqVO) {
        return oilProductMapper.selectPage(pageReqVO);
    }

    @Override
    public List<OilProductDO> getOilProductSimpleList() {
        return oilProductMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public OilProductImportRespVO importOilProductList(List<OilProductImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(OIL_PRODUCT_IMPORT_LIST_IS_EMPTY);
        }

        OilProductImportRespVO respVO = OilProductImportRespVO.builder()
                .createOilCodes(new ArrayList<>())
                .updateOilCodes(new ArrayList<>())
                .failureOilCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importOilProduct -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importOilProduct.getOilCode())) {
                respVO.getFailureOilCodes().put("第 " + currentIndex + " 行", "油品编码不能为空");
                return;
            }

            OilProductDO existOilProduct = oilProductMapper.selectByOilCode(importOilProduct.getOilCode());
            if (existOilProduct == null) {
                OilProductDO oilProduct = BeanUtils.toBean(importOilProduct, OilProductDO.class);
                oilProductMapper.insert(oilProduct);
                respVO.getCreateOilCodes().add(importOilProduct.getOilCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureOilCodes().put(importOilProduct.getOilCode(), "油品编码已存在");
                return;
            }
            OilProductDO updateOilProduct = BeanUtils.toBean(importOilProduct, OilProductDO.class);
            updateOilProduct.setId(existOilProduct.getId());
            oilProductMapper.updateById(updateOilProduct);
            respVO.getUpdateOilCodes().add(importOilProduct.getOilCode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (oilProductMapper.selectById(id) == null) {
            throw exception(OIL_PRODUCT_NOT_EXISTS);
        }
    }

    private void validateOilCodeUnique(Long id, String oilCode) {
        OilProductDO existing = oilProductMapper.selectByOilCode(oilCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(OIL_PRODUCT_CODE_DUPLICATE, oilCode);
        }
    }

}
